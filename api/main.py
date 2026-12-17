"""
FastAPI Backend for Lead Generation Tool
Complete API with authentication, user management, and lead generation
"""

from fastapi import FastAPI, HTTPException, Depends, status, BackgroundTasks, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr, Field
from typing import Any, Optional, List, Dict
from datetime import datetime, timedelta
from contextlib import asynccontextmanager
import jwt
import bcrypt
import sqlite3
import json
import os
import sys
from pathlib import Path
import logging
from json import JSONEncoder
import uuid
import time
import threading
import traceback
import asyncio
import csv
import importlib.util
import re
from io import StringIO

# Custom JSON Encoder for datetime objects
class DateTimeEncoder(JSONEncoder):
    def default(self, obj):
        if isinstance(obj, datetime):
            return obj.isoformat()
        return super().default(obj)

# Add required directories to path for imports
sys.path.append(str(Path(__file__).parent.parent))
sys.path.append(str(Path(__file__).parent.parent / 'backend' / 'app' / 'core'))
sys.path.append(str(Path(__file__).parent.parent / 'archive'))

# Import core modules (REQUIRED)
from backend.app.core.data_models import LeadProfile
from backend.app.core import database
from backend.app.core import subscription_manager
from backend.app.core import config
from backend.app.core.db_paths import USERS_DB_PATH, LEADS_DB_PATH
from backend.app.core.revenue_intelligence import attach_revenue_intelligence
from backend.app.core import autonomous_workflow
from backend.app.core import security as app_security
from backend.app.core import governance as app_governance
from backend.app.core.agentic_harness import AgenticRevenueHarness
from backend.app.core.company_intelligence import (
    CompanyIntelligenceStore,
    enrich_results_with_company_intelligence,
    init_company_intelligence_db,
)

# Import Lead Reservation System
from backend.app.core.lead_reservation_system import (
    LeadReservationSystem,
    ICPParams,
    check_leads_before_pipeline,
    reserve_leads_after_pipeline,
    get_customer_sending_domain,
    init_domain_pool
)

# Import old system (OPTIONAL - for backward compatibility)
# Make these optional since new pipeline system doesn't need them
try:
    if os.getenv("ENABLE_LEGACY_SYSTEM", "false").lower() not in {"1", "true", "yes"}:
        raise ImportError("Legacy system disabled; new pipeline routes do not require it")
    from orchestrator import orchestrator  # ⚠️ Legacy system only (Pipeline 2 now self-contained!)
    from main_crew_with_responses import run_prospecting_pipeline, process_single_lead
    from email_response_handler import EmailResponseHandler
    from batch_email_scheduler import scheduler as batch_scheduler
    OLD_SYSTEM_AVAILABLE = True
    logger_temp = logging.getLogger(__name__)
    logger_temp.info("✅ Old system modules loaded (for backward compatibility)")
except Exception as e:
    OLD_SYSTEM_AVAILABLE = False
    orchestrator = None
    run_prospecting_pipeline = None
    process_single_lead = None
    EmailResponseHandler = None
    batch_scheduler = None
    logger_temp = logging.getLogger(__name__)
    logger_temp.warning(f"⚠️ Old system modules not available: {e}")
    logger_temp.info("ℹ️ Running with new pipeline system only")

# Import subscription routes - it's in the same api folder
import sys
from pathlib import Path
api_dir = Path(__file__).parent
if str(api_dir) not in sys.path:
    sys.path.insert(0, str(api_dir))

from auth_deps import (
    SECRET_KEY,
    ALGORITHM,
    ACCESS_TOKEN_EXPIRE_MINUTES,
    security,
    hash_password,
    verify_password,
    create_access_token,
    get_current_user,
    require_admin,
)

try:
    from subscription_routes import router as subscription_router
except ImportError:
    # Fallback if subscription_routes not found
    logger = logging.getLogger(__name__)
    logger.warning("⚠️ subscription_routes not found, skipping subscription endpoints")
    subscription_router = None

# ==================== LIFESPAN MANAGER ====================

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize on startup and cleanup on shutdown"""
    # Startup
    logger.info("🚀 Lead Generation API starting...")
    init_users_db()
    init_pipeline_jobs_db()
    autonomous_workflow.init_autonomous_workflow_db()
    init_company_intelligence_db()
    database.init_db()
    subscription_manager.init_subscription_db()
    app_governance.init_governance_db(USERS_DB_PATH)
    
    # Initialize Lead Reservation System
    lrs = LeadReservationSystem()
    logger.info("✅ Lead Reservation System initialized")
    
    # Initialize domain pool with default domains (if empty)
    try:
        domains = lrs.get_domain_pool_status()
        if not domains:
            # Add some default domains - replace with your actual domains
            default_domains = [
                "outreach1.yourdomain.com",
                "outreach2.yourdomain.com",
                "outreach3.yourdomain.com",
            ]
            for domain in default_domains:
                lrs.add_domain_to_pool(domain, daily_limit=100)
            logger.info(f"✅ Domain pool initialized with {len(default_domains)} domains")
    except Exception as e:
        logger.warning(f"⚠️ Could not initialize domain pool: {e}")
    
    logger.info("✅ All databases initialized")
    
    yield
    
    # Shutdown
    logger.info("👋 Lead Generation API shutting down...")

# Initialize FastAPI
app = FastAPI(
    title="AI Automated Lead Generation API",
    description="AI-powered B2B lead generation and outreach automation",
    version="1.0.0",
        lifespan=lifespan
)

# CORS configuration - Allow frontend to connect
_cors_env = os.getenv("CORS_ORIGINS", "*").strip()
_allowed_origins = ["*"] if _cors_env == "*" else [o.strip() for o in _cors_env.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=True if _allowed_origins != ["*"] else False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition", "X-CSV-Path", "X-Request-ID", "X-Process-Time-Ms"],
)

# Multi-tenant & production flags
INCLUDE_LEGACY_GLOBAL_LEADS = os.getenv("INCLUDE_LEGACY_GLOBAL_LEADS", "false").lower() in {"1", "true", "yes"}

# Logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@app.middleware("http")
async def request_observability_middleware(request: Request, call_next):
    """Attach correlation IDs and latency headers to every HTTP request."""
    request_id = (request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]).strip()[:64]
    request.state.request_id = request_id
    started = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Process-Time-Ms"] = str(elapsed_ms)
    if request.url.path.startswith("/api/") and response.status_code >= 400:
        logger.warning(
            f"req_id={request_id} method={request.method} path={request.url.path} status={response.status_code} ms={elapsed_ms}"
        )
    return response

# ==================== DATABASE MODELS ====================

def init_users_db():
    """Initialize users database"""
    conn = sqlite3.connect(USERS_DB_PATH)
    cursor = conn.cursor()
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            full_name TEXT,
            company TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_login TIMESTAMP,
            is_active BOOLEAN DEFAULT 1,
            subscription_tier TEXT DEFAULT 'starter',
            role TEXT DEFAULT 'user'
        )
    ''')
    cursor.execute("PRAGMA table_info(users)")
    user_cols = {row[1] for row in cursor.fetchall()}
    if "role" not in user_cols:
        cursor.execute("ALTER TABLE users ADD COLUMN role TEXT DEFAULT 'user'")
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS api_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            endpoint TEXT NOT NULL,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            cost REAL DEFAULT 0.0,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    ''')
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS campaigns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            status TEXT DEFAULT 'draft',
            icp_config TEXT,
            leads_count INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS workspace_profiles (
            user_id INTEGER PRIMARY KEY,
            company_name TEXT,
            website_url TEXT,
            engagement_model TEXT DEFAULT 'custom_engineering',
            value_proposition TEXT,
            booking_link TEXT,
            target_locations TEXT,
            byok_keys TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS draft_batches (
            file_id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            icp_topic TEXT,
            pipeline_source TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS email_settings (
            user_id INTEGER PRIMARY KEY,
            email_mode TEXT NOT NULL DEFAULT 'personal',
            user_email_prefix TEXT,
            provider TEXT,
            from_email TEXT,
            from_name TEXT,
            config TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    ''')
    
    conn.commit()
    conn.close()

def init_pipeline_jobs_db():
    """Initialize pipeline jobs tracking database"""
    conn = sqlite3.connect(USERS_DB_PATH)
    cursor = conn.cursor()
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS pipeline_jobs (
            id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            pipeline_type TEXT NOT NULL,
            config TEXT,
            status TEXT DEFAULT 'queued',
            progress INTEGER DEFAULT 0,
            progress_message TEXT,
            results TEXT,
            error TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            started_at TIMESTAMP,
            completed_at TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_pipeline_jobs_user 
        ON pipeline_jobs(user_id)
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_pipeline_jobs_status 
        ON pipeline_jobs(status)
    ''')
    
    conn.commit()
    conn.close()

# Initialize databases
init_users_db()
init_pipeline_jobs_db()
autonomous_workflow.init_autonomous_workflow_db()
init_company_intelligence_db()
database.init_db()
app_governance.init_governance_db(USERS_DB_PATH)

# ==================== PYDANTIC MODELS ====================

class UserRegister(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=8)
    full_name: str
    company: Optional[str] = None

class UserLogin(BaseModel):
    email: EmailStr
    password: str

class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: Dict

class ICPConfig(BaseModel):
    topic: str = Field(..., description="Industry or topic to target")
    domains: List[str] = Field(..., description="Industry domains")
    locations: List[str] = Field(..., description="Geographic locations")
    titles: List[str] = Field(..., description="Job titles to target")
    num_leads: int = Field(default=10, ge=1, le=100)

class CampaignCreate(BaseModel):
    name: str
    icp_config: ICPConfig

class CampaignResponse(BaseModel):
    id: int
    name: str
    status: str
    leads_count: int
    created_at: str

class LeadResponse(BaseModel):
    id: int
    company_name: str
    contact_name: Optional[str] = None
    email: Optional[str] = None
    status: str
    priority_score: Optional[int] = None
    created_at: Optional[str] = None

# ==================== PIPELINE MODELS ====================

class Pipeline1Config(BaseModel):
    """Pipeline 1 Verified - Quality leads with email verification"""
    topic: str = Field(..., description="Industry or topic to target")
    domains: str = Field(..., description="Comma-separated industry domains")
    locations: str = Field(..., description="Comma-separated locations")
    titles: str = Field(..., description="Comma-separated job titles")
    num_companies: int = Field(default=5, ge=1, le=10, description="Number of companies (5-10)")

class Pipeline2Config(BaseModel):
    """Pipeline 2 Volume - Apollo direct search for high volume"""
    topic: Optional[str] = Field(None, description="Optional industry/topic context for search refinement")
    domains: str = Field(..., description="Comma-separated industry domains")
    locations: str = Field(..., description="Comma-separated locations")
    titles: str = Field(..., description="Comma-separated job titles")
    num_leads: int = Field(default=100, ge=50, le=500, description="Number of leads (50-500)")
    verify_intent: bool = Field(default=False, description="Verify company buying intent before Apollo email enrichment")

class Pipeline3Config(BaseModel):
    """Pipeline 3 Intent - Intent-based discovery via LinkedIn engagement"""
    topic: str = Field(..., description="Industry or topic with pain points")
    domains: str = Field(..., description="Comma-separated industry domains")
    locations: str = Field(..., description="Comma-separated locations")
    titles: str = Field(..., description="Comma-separated job titles")
    num_leads: Optional[int] = Field(default=None, ge=10, le=100, description="Optional max leads limit (for cost control, default: unlimited)")

class PipelineJobResponse(BaseModel):
    job_id: str
    pipeline_type: str
    status: str
    message: str


class SubscriptionUpgradeRequest(BaseModel):
    user_id: Optional[int] = None
    new_tier: str = Field(..., pattern="^(starter|alpha|beta|premium)$")


class AutonomousWorkflowStartRequest(BaseModel):
    job_id: str = Field(..., description="Completed pipeline job ID to turn into an autonomous workflow")
    icp_topic: str = Field("", description="Topic used for email personalization")
    generate_email: bool = Field(default=True, description="Generate personalized email drafts for leads with email")
    require_approval: bool = Field(default=True, description="Require human approval before sending emails")
    auto_send_email: bool = Field(default=False, description="Automatically send drafts when approval is not required")
    enable_voice_assistant: bool = Field(default=False, description="Queue voice follow-up only for warm qualified leads")
    voice_provider: str = Field(default="twilio_openai_realtime")
    voice_min_revenue_score: int = Field(default=72, ge=0, le=100)
    public_base_url: Optional[str] = Field(default=None, description="Public backend base URL for tracking links")


class AutonomousWorkflowEventRequest(BaseModel):
    lead_key: str
    event_type: str = Field(..., description="open, click, reply, meeting_booked, crm_synced, voice_completed")
    subject: Optional[str] = None
    body: Optional[str] = None
    metadata: Optional[Dict] = None


class ReplyClassificationRequest(BaseModel):
    subject: Optional[str] = ""
    body: str
    workflow_id: Optional[str] = None
    lead_key: Optional[str] = None


class VoiceQueueRequest(BaseModel):
    enable_voice: bool = True
    voice_min_revenue_score: int = Field(default=72, ge=0, le=100)
    voice_provider: str = Field(default="twilio_openai_realtime")


class CompanyResearchRequest(BaseModel):
    name: Optional[str] = None
    domain: Optional[str] = None
    industry: Optional[str] = None
    description: Optional[str] = None
    topic: Optional[str] = None
    location: Optional[str] = None


class LeadDiscoveryRequest(BaseModel):
    pipeline_type: str = Field(default="verified", description="verified, volume, or intent")
    topic: str = Field(..., description="Industry, problem, or buying-intent topic")
    domains: str = Field(..., description="Comma-separated industries/domains")
    locations: str = Field(default="United States", description="Comma-separated target locations")
    titles: str = Field(default="CEO, Founder, VP Sales", description="Comma-separated buyer titles")
    num_leads: Optional[int] = Field(default=None, ge=1, le=500)
    num_companies: Optional[int] = Field(default=None, ge=1, le=50)
    verify_intent: bool = Field(default=False)


class LeadScoringRequest(BaseModel):
    lead: Optional[Dict[str, Any]] = None
    leads: Optional[List[Dict[str, Any]]] = None
    icp_config: Optional[Dict[str, Any]] = None


class OutreachGenerateRequest(BaseModel):
    lead: Dict[str, Any]
    icp_topic: Optional[str] = ""


class MeetingBookingRequest(BaseModel):
    lead_key: str
    meeting_time: Optional[str] = None
    meeting_url: Optional[str] = None
    notes: Optional[str] = None


class CRMSyncRequest(BaseModel):
    lead_key: str
    crm_name: str = Field(default="manual")
    crm_record_url: Optional[str] = None
    status: str = Field(default="synced")
    notes: Optional[str] = None


KNOWN_DECISION_MAKER_TITLES = [
    "Chief Revenue Officer",
    "Chief Sales Officer",
    "Director Revenue Operations",
    "Director of Revenue Operations",
    "Head of Sales Development",
    "Head of Business Development",
    "Head of Revenue Operations",
    "VP Sales",
    "VP of Sales",
    "Vice President Sales",
    "Vice President of Sales",
    "Revenue Operations Director",
    "Sales Development Director",
    "Director Sales Development",
    "Director of Sales Development",
    "Sales Operations Director",
    "Director Sales Operations",
    "Director of Sales Operations",
    "CRO",
]


def normalize_title_list(titles) -> str:
    """Normalize pasted comma/newline title input into a clean comma-separated list."""
    if isinstance(titles, list):
        raw = ", ".join(str(title) for title in titles)
    else:
        raw = str(titles or "")

    raw = re.sub(r"[\r\n;|]+", ",", raw)
    raw = re.sub(r"\s+", " ", raw).strip()
    if not raw:
        return ""

    normalized = []
    seen = set()
    for chunk in [part.strip() for part in raw.split(",") if part.strip()]:
        matches = []
        for known in KNOWN_DECISION_MAKER_TITLES:
            match = re.search(rf"\b{re.escape(known)}\b", chunk, flags=re.IGNORECASE)
            if match:
                matches.append((match.start(), known))

        parts = [title for _, title in sorted(matches)] if matches else [chunk]
        for title in parts:
            key = title.lower()
            if key not in seen:
                seen.add(key)
                normalized.append(title)

    return ", ".join(normalized)

# ==================== AUTHENTICATION & READINESS ====================

def _client_ip(request: Optional[Request]) -> str:
    if request is None:
        return "unknown"
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


@app.get("/api")
@app.get("/api/health")
async def root():
    """API health & readiness probe (checks SQLite, disk space, and configured providers)."""
    readiness = app_governance.system_readiness_snapshot(USERS_DB_PATH)
    return {
        "status": "online" if readiness.get("database_ok") else "degraded",
        "health_status": "healthy" if readiness.get("database_ok") else "degraded",
        "message": "Autonomous Lead Generation API",
        "version": "1.0.0",
        "timestamp": datetime.utcnow().isoformat(),
        "readiness": readiness,
    }


@app.post("/api/auth/register", response_model=Token)
async def register(user: UserRegister, req: Request):
    """Register a new user"""
    allowed, retry_after = app_security.rate_limiter.check(f"register:{_client_ip(req)}", limit=10, window_seconds=300)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many registration attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )
    conn = None
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        # Check if user exists
        cursor.execute("SELECT id FROM users WHERE email = ?", (user.email,))
        if cursor.fetchone():
            conn.close()
            raise HTTPException(status_code=400, detail="Email already registered")
        
        # Hash password and create user (default to 'starter' free trial workspace)
        password_hash = hash_password(user.password)
        role = "admin" if user.email.lower() in {e.strip().lower() for e in os.getenv("ADMIN_EMAILS", "").split(",") if e.strip()} else "user"
        cursor.execute(
            "INSERT INTO users (email, password_hash, full_name, company, subscription_tier, role) VALUES (?, ?, ?, ?, 'starter', ?)",
            (user.email, password_hash, user.full_name, user.company, role)
        )
        conn.commit()
        
        # Get created user
        user_id = cursor.lastrowid
        cursor.execute("SELECT * FROM users WHERE id = ?", (user_id,))
        row = cursor.fetchone()
        
        if not row:
            conn.close()
            raise HTTPException(status_code=500, detail="Failed to create user")
        
        created_user = dict(row)
        conn.close()
        
        # Create access token
        access_token = create_access_token({"user_id": user_id, "email": user.email})
        
        # Remove password hash from response
        created_user.pop('password_hash', None)
        app_governance.log_governance_event(
            user_id=user_id,
            action="user_registered",
            resource_type="user",
            resource_id=str(user_id),
            request_id=getattr(req.state, "request_id", ""),
        )
        logger.info(f"New user registered: {user.email}")
        
        return {
            "access_token": access_token,
            "token_type": "bearer",
            "user": created_user
        }
        
    except HTTPException:
        raise
    except sqlite3.IntegrityError as e:
        if conn:
            conn.close()
        logger.error(f"Integrity error during registration: {e}")
        raise HTTPException(status_code=400, detail="Email already registered")
    except Exception as e:
        if conn:
            conn.close()
        logger.error(f"Registration error: {type(e).__name__}: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"Registration failed: {str(e)}")


@app.post("/api/auth/login", response_model=Token)
async def login(user: UserLogin, req: Request):
    """Login user"""
    allowed, retry_after = app_security.rate_limiter.check(
        f"login:{_client_ip(req)}:{user.email.lower()}", limit=20, window_seconds=300
    )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts. Please try again shortly.",
            headers={"Retry-After": str(retry_after)},
        )
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        # Get user
        cursor.execute("SELECT * FROM users WHERE email = ?", (user.email,))
        db_user = cursor.fetchone()
        
        if not db_user:
            conn.close()
            app_governance.log_governance_event(
                user_id=None,
                action="login_failed",
                resource_type="auth",
                resource_id=user.email,
                outcome="denied",
                request_id=getattr(req.state, "request_id", ""),
            )
            raise HTTPException(status_code=401, detail="Invalid email or password")
        
        db_user = dict(db_user)
        
        # Verify password
        if not verify_password(user.password, db_user['password_hash']):
            conn.close()
            app_governance.log_governance_event(
                user_id=db_user.get("id"),
                action="login_failed",
                resource_type="auth",
                resource_id=user.email,
                outcome="denied",
                request_id=getattr(req.state, "request_id", ""),
            )
            raise HTTPException(status_code=401, detail="Invalid email or password")
        
        if not db_user['is_active']:
            conn.close()
            raise HTTPException(status_code=403, detail="Account is disabled")
        
        # Update last login
        cursor.execute(
            "UPDATE users SET last_login = ? WHERE id = ?",
            (datetime.utcnow(), db_user['id'])
        )
        conn.commit()
        conn.close()
        
        # Create access token
        access_token = create_access_token({
            "user_id": db_user['id'],
            "email": db_user['email']
        })
        
        # Remove password hash
        db_user.pop('password_hash', None)
        app_governance.log_governance_event(
            user_id=db_user['id'],
            action="login_succeeded",
            resource_type="auth",
            resource_id=str(db_user['id']),
            request_id=getattr(req.state, "request_id", ""),
        )
        logger.info(f"User logged in: {user.email}")
        
        return {
            "access_token": access_token,
            "token_type": "bearer",
            "user": db_user
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Login error: {e}")
        raise HTTPException(status_code=500, detail="Login failed")

@app.get("/api/auth/me")
async def get_me(current_user: Dict = Depends(get_current_user)):
    """Get current user profile"""
    current_user.pop('password_hash', None)
    return current_user


def _subscription_payload(user: Dict) -> Dict:
    tier = (user.get("subscription_tier") or "starter").lower()
    if tier == "free":
        tier = "starter"
    is_active = tier in {"starter", "alpha", "beta", "premium"}
    is_beta = tier in {"beta", "premium"}
    monthly_limit = 3000 if is_beta else 1500 if tier == "alpha" else 50
    daily_batch = 100 if is_beta else 50 if tier == "alpha" else 15
    return {
        "tier": tier,
        "status": "active" if is_active else "none",
        "monthly_email_limit": monthly_limit,
        "daily_batch": daily_batch,
        "pipeline_1_enabled": is_active,
        "pipeline_2_enabled": is_active,
        "pipeline_3_enabled": is_beta,
        "expires_at": (datetime.utcnow() + timedelta(days=30)).isoformat(),
    }


def _set_user_subscription(user_id: int, tier: str) -> Dict:
    tier = (tier or "starter").lower()
    if tier not in {"starter", "alpha", "beta", "premium"}:
        raise HTTPException(status_code=400, detail="Invalid subscription tier")
    conn = sqlite3.connect(USERS_DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET subscription_tier = ? WHERE id = ?", (tier, user_id))
    conn.commit()
    cursor.execute("SELECT * FROM users WHERE id = ?", (user_id,))
    row = cursor.fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="User not found")
    user = dict(row)
    user.pop("password_hash", None)
    return user


@app.post("/api/subscribe")
async def subscribe_user(
    user_id: Optional[int] = None,
    subscription_tier: str = "alpha",
    current_user: Dict = Depends(get_current_user),
):
    """Persist a selected subscription tier for the logged-in user."""
    target_user_id = user_id or current_user["id"]
    if int(target_user_id) != int(current_user["id"]):
        raise HTTPException(status_code=403, detail="Cannot update another user's subscription")
    updated_user = _set_user_subscription(target_user_id, subscription_tier)
    return {
        "status": "success",
        "user": updated_user,
        "subscription": _subscription_payload(updated_user),
    }


@app.get("/api/subscription/status")
async def subscription_status(
    user_id: Optional[int] = None,
    current_user: Dict = Depends(get_current_user),
):
    """Return the server-side subscription state for the logged-in user."""
    target_user_id = user_id or current_user["id"]
    if int(target_user_id) != int(current_user["id"]):
        raise HTTPException(status_code=403, detail="Cannot read another user's subscription")
    current_user.pop("password_hash", None)
    return {
        "status": "success",
        "user": current_user,
        "subscription": _subscription_payload(current_user),
    }


@app.post("/api/subscription/upgrade")
async def upgrade_subscription(
    request: SubscriptionUpgradeRequest,
    current_user: Dict = Depends(get_current_user),
):
    """Upgrade or downgrade the logged-in user's tier."""
    target_user_id = request.user_id or current_user["id"]
    if int(target_user_id) != int(current_user["id"]):
        raise HTTPException(status_code=403, detail="Cannot update another user's subscription")
    updated_user = _set_user_subscription(target_user_id, request.new_tier)
    return {
        "status": "success",
        "user": updated_user,
        "subscription": _subscription_payload(updated_user),
    }

@app.post("/api/campaigns", response_model=CampaignResponse)
async def create_campaign(
    campaign: CampaignCreate,
    background_tasks: BackgroundTasks,
    current_user: Dict = Depends(get_current_user)
):
    """Create a new lead generation campaign"""
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        cursor = conn.cursor()
        
        # Create campaign
        cursor.execute(
            "INSERT INTO campaigns (user_id, name, status, icp_config) VALUES (?, ?, ?, ?)",
            (
                current_user['id'],
                campaign.name,
                'processing',
                json.dumps(campaign.icp_config.dict())
            )
        )
        conn.commit()
        campaign_id = cursor.lastrowid
        conn.close()
        
        # Start background task to process leads
        background_tasks.add_task(
            process_campaign,
            campaign_id,
            current_user['id'],
            campaign.icp_config.dict()
        )
        
        logger.info(f"Campaign created: {campaign.name} by user {current_user['email']}")
        
        return {
            "id": campaign_id,
            "name": campaign.name,
            "status": "processing",
            "leads_count": 0,
            "created_at": datetime.utcnow().isoformat()
        }
        
    except Exception as e:
        logger.error(f"Campaign creation error: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to create campaign: {str(e)}")

@app.get("/api/campaigns")
async def get_campaigns(current_user: Dict = Depends(get_current_user)):
    """Get all campaigns for current user, merging pipeline jobs and legacy campaigns"""
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        # 1. Fetch legacy campaigns
        cursor.execute(
            "SELECT id, name, status, created_at, COALESCE(leads_count, 0) as leads_count FROM campaigns WHERE user_id = ? ORDER BY created_at DESC",
            (current_user['id'],)
        )
        legacy_campaigns = [dict(row) for row in cursor.fetchall()]

        # 2. Fetch completed/running pipeline jobs as campaigns
        cursor.execute(
            """
            SELECT id, pipeline_type, config, results, status, created_at, completed_at
            FROM pipeline_jobs
            WHERE user_id = ?
            ORDER BY COALESCE(completed_at, created_at) DESC
            LIMIT 50
            """,
            (current_user['id'],)
        )
        job_rows = cursor.fetchall()
        conn.close()

        pipeline_campaigns = []
        import json as _json
        for job in job_rows:
            try:
                cfg = _json.loads(job['config'] or '{}') if isinstance(job['config'], str) else (job['config'] or {})
            except Exception:
                cfg = {}
            try:
                res = _json.loads(job['results'] or '{}') if isinstance(job['results'], str) else (job['results'] or {})
            except Exception:
                res = {}
            leads = res.get('leads', []) or []
            topic = cfg.get('topic') or cfg.get('keyword') or cfg.get('search_query') or job['pipeline_type'].capitalize()
            p_name = f"{job['pipeline_type'].capitalize()}: {topic}"
            pipeline_campaigns.append({
                "id": job['id'],
                "name": p_name,
                "status": job['status'],
                "leads_count": len(leads),
                "created_at": str(job['created_at'])
            })
        
        return pipeline_campaigns + legacy_campaigns
        
    except Exception as e:
        logger.error(f"Get campaigns error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch campaigns")

@app.get("/api/campaigns/{campaign_id}")
async def get_campaign(
    campaign_id: int,
    current_user: Dict = Depends(get_current_user)
):
    """Get campaign details"""
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute(
            "SELECT * FROM campaigns WHERE id = ? AND user_id = ?",
            (campaign_id, current_user['id'])
        )
        campaign = cursor.fetchone()
        conn.close()
        
        if not campaign:
            raise HTTPException(status_code=404, detail="Campaign not found")
        
        return dict(campaign)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Get campaign error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch campaign")

@app.get("/api/campaigns/{campaign_id}/leads", response_model=List[LeadResponse])
async def get_campaign_leads(
    campaign_id: int,
    current_user: Dict = Depends(get_current_user)
):
    """Get all leads for a campaign"""
    try:
        # Verify campaign ownership
        conn = sqlite3.connect(USERS_DB_PATH)
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id FROM campaigns WHERE id = ? AND user_id = ?",
            (campaign_id, current_user['id'])
        )
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="Campaign not found")
        conn.close()
        
        # Get leads from main database
        leads = database.get_all_leads()  # You may need to add this function
        
        # Format leads for response
        lead_responses = []
        for lead in leads:
            lead_responses.append({
                "id": lead.id,
                "company_name": lead.company_name,
                "contact_name": lead.decision_maker.name if lead.decision_maker else None,
                "email": lead.decision_maker.email if lead.decision_maker else None,
                "status": lead.status,
                "priority_score": lead.priority_score,
                "created_at": None  # Add timestamp if available
            })
        
        return lead_responses
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Get leads error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch leads")

@app.post("/api/leads/generate")
async def generate_leads_dual_pipeline(
    icp_config: ICPConfig,
    background_tasks: BackgroundTasks,
    current_user: Dict = Depends(get_current_user)
):
    """
    Generate leads using DUAL PIPELINE approach
    - Pipeline 1 (Quality): Web → LinkedIn → Apollo → Enrichment → Verified Leads
    - Pipeline 2 (Volume): Apollo Direct ICP → Batch Queue → Volume Leads
    Both pipelines run in parallel
    """
    try:
        if not OLD_SYSTEM_AVAILABLE or orchestrator is None:
            # Redirect to the new pipeline system
            raise HTTPException(
                status_code=400,
                detail=(
                    "Legacy dual-pipeline endpoint is disabled. "
                    "Use POST /api/pipeline/verified (Pipeline 1), "
                    "POST /api/pipeline/volume (Pipeline 2), or "
                    "POST /api/pipeline/intent (Pipeline 3) instead."
                )
            )
        
        # Prepare inputs for both pipelines
        pipeline_inputs = {
            'topic': icp_config.topic,
            'domains': icp_config.domains,
            'locations': icp_config.locations,
            'titles': icp_config.titles,
            'num_leads': icp_config.num_leads,
            'excluded_companies': database.get_all_company_names() if hasattr(database, 'get_all_company_names') else []
        }
        
        # Run dual pipeline in background
        background_tasks.add_task(
            orchestrator.run_dual_pipeline,
            pipeline_inputs
        )
        
        logger.info(f"Dual pipeline lead generation started by {current_user['email']}")
        
        return {
            "status": "processing",
            "message": "🚀 Dual pipeline started: Pipeline 1 (Quality) and Pipeline 2 (Volume) running in parallel",
            "pipelines": {
                "pipeline1": {
                    "name": "Quality (Verified Leads)",
                    "estimated_leads": icp_config.num_leads,
                    "estimated_time_minutes": icp_config.num_leads * 0.5,
                    "description": "Web research → LinkedIn verification → Apollo enrichment → Sent immediately"
                },
                "pipeline2": {
                    "name": "Volume Leads",
                    "estimated_leads": icp_config.num_leads * 2,
                    "estimated_time_minutes": 2,
                    "description": "Apollo direct ICP search → Queued for daily batch sending (50/day)"
                }
            },
            "total_estimated_leads": icp_config.num_leads * 3,
            "check_back_seconds": 30
        }
        
    except Exception as e:
        logger.error(f"Dual pipeline generation error: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to start dual pipeline: {str(e)}")


@app.get("/api/leads")
async def get_leads(
    status: Optional[str] = None,
    current_user: Dict = Depends(get_current_user)
):
    """Get all leads with optional status filter"""
    try:
        if status:
            leads = database.get_leads_by_status(status)
        else:
            leads = database.get_all_leads() if hasattr(database, 'get_all_leads') else []
        
        # Format leads
        lead_responses = []
        for lead in leads:
            lead_responses.append({
                "id": lead.id,
                "company_name": lead.company_name,
                "website": lead.website,
                "contact_name": lead.decision_maker.name if lead.decision_maker else None,
                "contact_title": lead.decision_maker.title if lead.decision_maker else None,
                "email": lead.decision_maker.email if lead.decision_maker else None,
                "status": lead.status,
                "priority_score": lead.priority_score,
                "enrichment_data": lead.enrichment_data.dict() if lead.enrichment_data else None,
                "personalized_email": lead.personalized_email.dict() if lead.personalized_email else None
            })
        
        return {
            "total": len(lead_responses),
            "leads": lead_responses
        }
        
    except Exception as e:
        logger.error(f"Get leads error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch leads")

@app.post("/api/leads/{lead_id}/process")
async def process_lead(
    lead_id: int,
    background_tasks: BackgroundTasks,
    current_user: Dict = Depends(get_current_user)
):
    """Process a single lead (enrich, score, personalize, send email)"""
    try:
        # Start background task
        background_tasks.add_task(process_single_lead, lead_id)
        
        return {
            "status": "processing",
            "message": f"Lead {lead_id} is being processed",
            "lead_id": lead_id
        }
        
    except Exception as e:
        logger.error(f"Process lead error: {e}")
        raise HTTPException(status_code=500, detail="Failed to process lead")

@app.post("/api/responses/check")
async def check_responses(
    background_tasks: BackgroundTasks,
    current_user: Dict = Depends(get_current_user)
):
    """Check for email responses and run cadence follow-up processing.
    
    Since legacy email sync is not configured, this reads from the cadence engine
    and returns the status of active outreach sequences, then triggers any due follow-ups.
    """
    try:
        import sqlite3 as _sqlite3
        from datetime import datetime as _dt
        cadence_db = USERS_DB_PATH
        
        # Count active cadence leads
        conn = _sqlite3.connect(cadence_db)
        c = conn.cursor()
        c.execute("""
            SELECT COUNT(*) FROM cadence_leads
            WHERE user_id = ? AND status NOT IN ('converted', 'opted_out', 'bounced')
        """, (current_user['id'],))
        active_count = c.fetchone()[0]
        
        # Count leads awaiting reply (sent but no reply within 24h)
        c.execute("""
            SELECT COUNT(*) FROM cadence_leads
            WHERE user_id = ? AND status = 'initial_sent'
            AND initial_sent_at < datetime('now', '-24 hours')
        """, (current_user['id'],))
        awaiting_reply = c.fetchone()[0]
        
        # Count upcoming follow-ups due
        c.execute("""
            SELECT COUNT(*) FROM cadence_leads
            WHERE user_id = ? AND status = 'initial_sent'
            AND followup_due_at <= datetime('now')
            AND followup_due_at IS NOT NULL
        """, (current_user['id'],))
        followups_due = c.fetchone()[0]

        conn.close()
        
        # Trigger the cadence engine to process any due follow-ups in background
        from backend.app.core.cadence_engine import process_automated_cadence
        
        async def run_cadence_bg():
            try:
                process_automated_cadence(user_id=current_user['id'])
            except Exception as _e:
                logger.warning(f"Background cadence processing warning: {_e}")
        
        background_tasks.add_task(run_cadence_bg)
        
        return {
            "status": "success",
            "replies_processed": awaiting_reply,
            "responses_sent": followups_due,
            "active_cadence_leads": active_count,
            "followups_due": followups_due,
            "note": (
                "Cadence engine scanned. Connect your email provider in Settings > Email "
                "to enable real inbox reply detection."
                if active_count == 0
                else f"{active_count} active outreach sequences. {followups_due} follow-ups due and queued."
            ),
            "errors": 0
        }
        
    except Exception as e:
        logger.error(f"Check responses error: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to check responses: {str(e)}")

@app.get("/api/dashboard/stats")
async def get_dashboard_stats(current_user: Dict = Depends(get_current_user)):
    """Get dashboard statistics from real completed pipeline jobs."""
    try:
        pipeline1_leads = _dedupe_lead_cards(
            _completed_job_leads_for_user(current_user["id"], "pipeline1")
            + [
                _legacy_lead_to_card(lead, "Web Research")
                for lead in _safe_legacy_leads_by_pipeline_source("pipeline1")
            ]
        )
        pipeline2_leads = _dedupe_lead_cards(
            _completed_job_leads_for_user(current_user["id"], "pipeline2")
            + [
                _legacy_lead_to_card(lead, "Apollo Direct")
                for lead in _safe_legacy_leads_by_pipeline_source("pipeline2")
            ]
        )
        pipeline3_leads = _dedupe_lead_cards(
            _completed_job_leads_for_user(current_user["id"], "pipeline3")
        )
        all_pipeline_leads = _dedupe_lead_cards(pipeline1_leads + pipeline2_leads + pipeline3_leads)

        hot_leads = sum(
            1 for lead in all_pipeline_leads
            if _score_for_lead_card(lead) >= 70
            or str(lead.get("revenue_tier") or "").lower() in {"hot", "high", "gold", "platinum"}
        )

        conn = sqlite3.connect(USERS_DB_PATH)
        cursor = conn.cursor()
        cursor.execute("""
            SELECT (SELECT COUNT(*) FROM campaigns WHERE user_id = ?) + 
                   (SELECT COUNT(*) FROM pipeline_jobs WHERE user_id = ?)
        """, (current_user['id'], current_user['id']))
        campaign_count = cursor.fetchone()[0]
        conn.close()

        total_cost = config.cost_tracker.get_total_cost() if hasattr(config, 'cost_tracker') else 0
        avg_score = (
            sum(_score_for_lead_card(lead) for lead in all_pipeline_leads) / len(all_pipeline_leads)
            if all_pipeline_leads else 0
        )

        return {
            "total_leads": len(all_pipeline_leads),
            "verified_leads": len(pipeline1_leads),
            "volume_leads": len(pipeline2_leads),
            "intent_leads": len(pipeline3_leads),
            "completed_leads": len(all_pipeline_leads),
            "hot_leads": hot_leads,
            "campaigns": campaign_count,
            "total_cost": round(total_cost, 2),
            "avg_lead_score": round(avg_score, 1),
            "response_rate": 0
        }
        
    except Exception as e:
        logger.error(f"Dashboard stats error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch stats")

# ==================== BACKGROUND TASKS ====================

def process_campaign(campaign_id: int, user_id: int, icp_config: Dict):
    """Background task to process a campaign"""
    try:
        logger.info(f"Processing campaign {campaign_id}")
        
        # Prepare inputs
        prospecting_inputs = {
            'topic': icp_config['topic'],
            'domains': icp_config['domains'],
            'locations': icp_config['locations'],
            'titles': icp_config['titles'],
            'num_leads': icp_config['num_leads'],
            'excluded_companies': database.get_all_company_names()
        }
        
        # Run prospecting
        run_prospecting_pipeline(prospecting_inputs)
        
        # Get verified leads
        leads = database.get_leads_by_status('verified')
        
        # Update campaign
        conn = sqlite3.connect(USERS_DB_PATH)
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE campaigns SET status = ?, leads_count = ? WHERE id = ?",
            ('completed', len(leads), campaign_id)
        )
        conn.commit()
        conn.close()
        
        logger.info(f"Campaign {campaign_id} completed with {len(leads)} leads")
        
    except Exception as e:
        logger.error(f"Campaign processing error: {e}")
        # Update campaign status to failed
        conn = sqlite3.connect(USERS_DB_PATH)
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE campaigns SET status = ? WHERE id = ?",
            ('failed', campaign_id)
        )
        conn.commit()
        conn.close()

# ==================== EMAIL ENDPOINTS ====================

class EmailSettings(BaseModel):
    """Email configuration - supports company domain, personal email, Smartlead, Instantly, and SMTP pool"""
    email_mode: str = Field(..., description="Email mode: company_domain or personal")
    from_name: Optional[str] = Field(None, description="Sender display name")
    # Company domain fields
    user_email_prefix: Optional[str] = Field(None, description="Email prefix for company domain")
    # Personal email fields
    provider: Optional[str] = Field(None, description="Email provider: gmail, sendgrid, smtp, smartlead, instantly")
    outreach_provider: Optional[str] = Field(None, description="Active outreach provider")
    from_email: Optional[str] = Field(None, description="Sender email address")
    # Gmail
    gmail_app_password: Optional[str] = None
    # SendGrid
    sendgrid_api_key: Optional[str] = None
    sendgrid_domain: Optional[str] = None
    # Custom SMTP
    smtp_host: Optional[str] = None
    smtp_port: Optional[int] = None
    smtp_username: Optional[str] = None
    smtp_password: Optional[str] = None
    # Enterprise Outreach Providers
    smartlead_api_key: Optional[str] = None
    smartlead_campaign_id: Optional[str] = None
    instantly_api_key: Optional[str] = None
    instantly_campaign_id: Optional[str] = None

class DomainCheckRequest(BaseModel):
    domain: str

class SendEmailRequest(BaseModel):
    lead_id: int
    subject: Optional[str] = None
    body: Optional[str] = None


_SENSITIVE_EMAIL_CFG_KEYS = (
    "gmail_app_password",
    "sendgrid_api_key",
    "smtp_password",
    "smartlead_api_key",
    "instantly_api_key",
)


def _is_masked_placeholder(val: Optional[str]) -> bool:
    s = str(val or "").strip()
    return not s or "..." in s or "****" in s


def _decrypt_email_config(raw_config: Optional[str]) -> Dict[str, Any]:
    if not raw_config:
        return {}
    try:
        cfg = json.loads(raw_config) if isinstance(raw_config, str) else dict(raw_config)
    except Exception:
        return {}
    for k in _SENSITIVE_EMAIL_CFG_KEYS:
        if cfg.get(k):
            try:
                cfg[k] = app_security.decrypt_secret_text(cfg[k])
            except Exception:
                pass
    return cfg


def _encrypt_email_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(cfg or {})
    for k in _SENSITIVE_EMAIL_CFG_KEYS:
        if out.get(k):
            out[k] = app_security.encrypt_secret_text(out[k])
    return out


@app.post("/api/settings/email")
async def save_email_settings(
    settings: EmailSettings,
    current_user: Dict = Depends(get_current_user)
):
    """Save email configuration for user"""
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        cursor = conn.cursor()
        
        # Create email_settings table if not exists
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS email_settings (
                user_id INTEGER PRIMARY KEY,
                email_mode TEXT NOT NULL DEFAULT 'personal',
                user_email_prefix TEXT,
                provider TEXT,
                from_email TEXT,
                from_name TEXT,
                config TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (id)
            )
        ''')
        
        # Preserve existing secrets if omitted or masked during partial updates
        import json
        cursor.execute("SELECT config FROM email_settings WHERE user_id = ?", (current_user['id'],))
        existing_row = cursor.fetchone()
        existing_cfg = _decrypt_email_config(existing_row[0]) if existing_row and existing_row[0] else {}

        def _resolve_secret(incoming: Optional[str], existing_val: Optional[str]) -> Optional[str]:
            if incoming is not None:
                cleaned = incoming.strip()
                if cleaned == "__CLEAR__":
                    return None
                if not _is_masked_placeholder(cleaned):
                    return cleaned
            return existing_val

        config = {}
        from_email = None
        provider = None
        
        if settings.email_mode == 'company_domain':
            # Centralized SendGrid - build email from prefix
            domain = os.getenv('COMPANY_DOMAIN', 'i2ai.com')
            from_email = f"{settings.user_email_prefix}@{domain}"
            provider = 'company_sendgrid'
            config['mode'] = 'company_domain'
        else:
            # Personal email mode
            from_email = settings.from_email
            provider = settings.provider
            if settings.provider == 'gmail':
                config['gmail_app_password'] = _resolve_secret(settings.gmail_app_password, existing_cfg.get('gmail_app_password'))
            elif settings.provider == 'sendgrid':
                config['sendgrid_api_key'] = _resolve_secret(settings.sendgrid_api_key, existing_cfg.get('sendgrid_api_key'))
                config['sendgrid_domain'] = settings.sendgrid_domain
            elif settings.provider == 'smtp':
                config['smtp_host'] = settings.smtp_host
                config['smtp_port'] = settings.smtp_port
                config['smtp_username'] = settings.smtp_username
                config['smtp_password'] = _resolve_secret(settings.smtp_password, existing_cfg.get('smtp_password'))
            elif settings.provider == 'smartlead':
                config['smartlead_api_key'] = _resolve_secret(settings.smartlead_api_key, existing_cfg.get('smartlead_api_key'))
                config['smartlead_campaign_id'] = settings.smartlead_campaign_id
            elif settings.provider == 'instantly':
                config['instantly_api_key'] = _resolve_secret(settings.instantly_api_key, existing_cfg.get('instantly_api_key'))
                config['instantly_campaign_id'] = settings.instantly_campaign_id
            
            resolved_smartlead = _resolve_secret(settings.smartlead_api_key, existing_cfg.get('smartlead_api_key'))
            if resolved_smartlead and (settings.smartlead_api_key or settings.provider == 'smartlead' or settings.outreach_provider == 'smartlead'):
                config['smartlead_api_key'] = resolved_smartlead
                config['smartlead_campaign_id'] = settings.smartlead_campaign_id or existing_cfg.get('smartlead_campaign_id')
            resolved_instantly = _resolve_secret(settings.instantly_api_key, existing_cfg.get('instantly_api_key'))
            if resolved_instantly and (settings.instantly_api_key or settings.provider == 'instantly' or settings.outreach_provider == 'instantly'):
                config['instantly_api_key'] = resolved_instantly
                config['instantly_campaign_id'] = settings.instantly_campaign_id or existing_cfg.get('instantly_campaign_id')
            if settings.outreach_provider:
                config['outreach_provider'] = settings.outreach_provider
        
        encrypted_cfg = _encrypt_email_config(config) if config else None
        # Save to database
        cursor.execute('''
            INSERT OR REPLACE INTO email_settings 
            (user_id, email_mode, user_email_prefix, provider, from_email, from_name, config, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ''', (
            current_user['id'],
            settings.email_mode,
            settings.user_email_prefix,
            provider,
            from_email,
            settings.from_name,
            json.dumps(encrypted_cfg) if encrypted_cfg else None
        ))
        
        conn.commit()
        conn.close()
        app_governance.log_governance_event(
            user_id=current_user['id'],
            action="email_settings_updated",
            resource_type="email_settings",
            resource_id=str(current_user['id']),
            details={"email_mode": settings.email_mode, "provider": provider},
        )
        logger.info(f"Email settings saved for user {current_user['id']} in {settings.email_mode} mode")
        return {"message": "Email settings saved successfully"}
        
    except Exception as e:
        logger.error(f"Save email settings error: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to save settings: {str(e)}")

@app.get("/api/settings/email")
async def get_email_settings(current_user: Dict = Depends(get_current_user)):
    """Get email configuration for user"""
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute(
            "SELECT email_mode, user_email_prefix, provider, from_email, from_name, config FROM email_settings WHERE user_id = ?",
            (current_user['id'],)
        )
        settings = cursor.fetchone()
        conn.close()
        
        if not settings:
            # Check if company domain is available
            key = os.getenv('COMPANY_SENDGRID_API_KEY')
            domain = os.getenv('COMPANY_DOMAIN', 'i2ai.com')
            return {
                "configured": False,
                "company_domain_available": bool(key and key != 'your_sendgrid_api_key_here'),
                "company_domain": domain
            }
        
        result = {
            "configured": True,
            "email_mode": settings['email_mode'],
            "from_name": settings['from_name']
        }
        
        if settings['email_mode'] == 'company_domain':
            result['user_email_prefix'] = settings['user_email_prefix']
            result['from_email'] = settings['from_email']
            result['company_domain'] = os.getenv('COMPANY_DOMAIN', 'i2ai.com')
        else:
            result['provider'] = settings['provider']
            result['from_email'] = settings['from_email']

        if 'config' in settings.keys() and settings['config']:
            try:
                cfg = _decrypt_email_config(settings['config'])
                result['has_gmail_app_password'] = bool(cfg.get('gmail_app_password'))
                result['has_sendgrid_api_key'] = bool(cfg.get('sendgrid_api_key'))
                result['has_smtp_password'] = bool(cfg.get('smtp_password'))
                result['has_smartlead_key'] = bool(cfg.get('smartlead_api_key'))
                result['has_instantly_key'] = bool(cfg.get('instantly_api_key'))
                result['gmail_app_password_preview'] = app_security.mask_secret(cfg.get('gmail_app_password'))
                result['sendgrid_api_key_preview'] = app_security.mask_secret(cfg.get('sendgrid_api_key'))
                result['smtp_password_preview'] = app_security.mask_secret(cfg.get('smtp_password'))
                result['smartlead_api_key'] = app_security.mask_secret(cfg.get('smartlead_api_key'))
                result['smartlead_campaign_id'] = cfg.get('smartlead_campaign_id')
                result['instantly_api_key'] = app_security.mask_secret(cfg.get('instantly_api_key'))
                result['instantly_campaign_id'] = cfg.get('instantly_campaign_id')
                result['outreach_provider'] = cfg.get('outreach_provider') or settings['provider']
                result['smtp_host'] = cfg.get('smtp_host')
                result['smtp_port'] = cfg.get('smtp_port')
                result['smtp_username'] = cfg.get('smtp_username')
            except Exception:
                pass
        
        return result
        
    except Exception as e:
        logger.error(f"Get email settings error: {e}")
        return {"configured": False}


@app.post("/api/deliverability/check-domain")
async def check_domain_deliverability(
    req: DomainCheckRequest,
    current_user: Dict = Depends(get_current_user)
):
    """Check DNS deliverability health (SPF, DKIM, DMARC, MX) and score for cold outreach."""
    domain = (req.domain or "").strip().lower()
    if "@" in domain:
        domain = domain.split("@", 1)[1]
    if not domain:
        raise HTTPException(status_code=400, detail="Valid domain or email address required")
    try:
        from backend.app.core.email_providers import DNSDeliverabilityValidator
        validator = DNSDeliverabilityValidator()
        report = validator.check_domain(domain)
        return report
    except Exception as exc:
        logger.error(f"DNS deliverability validation error for {domain}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


def _mask_secret(value: Optional[str]) -> str:
    v = (value or "").strip()
    if not v:
        return ""
    if len(v) <= 6:
        return "****"
    return f"{v[:3]}...{v[-4:]}"


class WorkspaceProfileRequest(BaseModel):
    company_name: Optional[str] = ""
    website_url: Optional[str] = ""
    engagement_model: Optional[str] = "custom_engineering"
    value_proposition: Optional[str] = ""
    booking_link: Optional[str] = ""
    target_locations: Optional[str] = ""
    apollo_api_key: Optional[str] = None
    serper_api_key: Optional[str] = None
    openai_api_key: Optional[str] = None
    groq_api_key: Optional[str] = None


class EmailTestRequest(BaseModel):
    to_email: Optional[EmailStr] = None


def _get_workspace_profile(user_id: int) -> Dict[str, Any]:
    """Load saved workspace offering profile and decrypted BYOK metadata."""
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM workspace_profiles WHERE user_id = ?",
            (user_id,),
        )
        row = cursor.fetchone()
        conn.close()
        if not row:
            return {}
        data = dict(row)
        try:
            raw_byok = json.loads(data.get("byok_keys") or "{}")
            data["byok"] = {
                k: app_security.decrypt_secret_text(v) if v else v
                for k, v in raw_byok.items()
            }
        except Exception:
            data["byok"] = {}
        return data
    except Exception:
        return {}


@app.get("/api/settings/profile")
async def get_workspace_profile(current_user: Dict = Depends(get_current_user)):
    """Get customer's company offering profile and BYOK integration status."""
    profile = _get_workspace_profile(current_user["id"])
    byok = profile.get("byok") or {}
    return {
        "status": "success",
        "profile": {
            "company_name": profile.get("company_name") or current_user.get("company") or "",
            "website_url": profile.get("website_url") or "",
            "engagement_model": profile.get("engagement_model") or "custom_engineering",
            "value_proposition": profile.get("value_proposition") or "",
            "booking_link": profile.get("booking_link") or "",
            "target_locations": profile.get("target_locations") or "",
            "has_apollo_key": bool(byok.get("apollo_api_key")),
            "has_serper_key": bool(byok.get("serper_api_key")),
            "has_openai_key": bool(byok.get("openai_api_key")),
            "has_groq_key": bool(byok.get("groq_api_key")),
            "apollo_key_preview": _mask_secret(byok.get("apollo_api_key")),
            "serper_key_preview": _mask_secret(byok.get("serper_api_key")),
            "openai_key_preview": _mask_secret(byok.get("openai_api_key")),
            "groq_key_preview": _mask_secret(byok.get("groq_api_key")),
        },
        "platform_capabilities": {
            "apollo_available": bool(os.getenv("APOLLO_API_KEY") or byok.get("apollo_api_key")),
            "serper_available": bool(os.getenv("SERPER_API_KEY") or byok.get("serper_api_key")),
            "llm_available": bool(os.getenv("OPENAI_API_KEY") or os.getenv("GROQ_API_KEY") or byok.get("openai_api_key") or byok.get("groq_api_key")),
        },
    }


@app.post("/api/settings/profile")
async def save_workspace_profile(
    request: WorkspaceProfileRequest,
    current_user: Dict = Depends(get_current_user),
):
    """Save customer's company profile, value proposition, booking link, and optional encrypted BYOK keys."""
    clean_website = (request.website_url or "").strip()
    if clean_website:
        # Reject local/metadata/private SSRF hostnames & IPs immediately
        from urllib.parse import urlparse
        import ipaddress
        probe = clean_website if clean_website.startswith(("http://", "https://")) else f"https://{clean_website}"
        parsed = urlparse(probe)
        host = (parsed.hostname or "").strip().lower()
        if parsed.scheme not in {"http", "https"} or not host or host in app_security._BLOCKED_HOSTNAMES or host.endswith((".local", ".internal", ".localhost")):
            raise HTTPException(status_code=400, detail="Website URL points to a disallowed internal or local address")
        try:
            ip = ipaddress.ip_address(host)
            if app_security._is_disallowed_ip(host):
                raise HTTPException(status_code=400, detail="Website URL points to a disallowed private/reserved IP")
        except ValueError:
            pass

    existing = _get_workspace_profile(current_user["id"])
    byok = dict(existing.get("byok") or {})

    for key_field in ("apollo_api_key", "serper_api_key", "openai_api_key", "groq_api_key"):
        incoming = getattr(request, key_field, None)
        if incoming is not None:
            cleaned = incoming.strip()
            if cleaned == "__CLEAR__":
                byok.pop(key_field, None)
            elif cleaned and "..." not in cleaned and "****" not in cleaned:
                byok[key_field] = cleaned

    encrypted_byok = {
        k: app_security.encrypt_secret_text(v) if v else v
        for k, v in byok.items()
    }

    conn = sqlite3.connect(USERS_DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT OR REPLACE INTO workspace_profiles (
            user_id, company_name, website_url, engagement_model,
            value_proposition, booking_link, target_locations, byok_keys, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """,
        (
            current_user["id"],
            (request.company_name or "").strip(),
            clean_website,
            (request.engagement_model or "custom_engineering").strip(),
            (request.value_proposition or "").strip(),
            (request.booking_link or "").strip(),
            (request.target_locations or "").strip(),
            json.dumps(encrypted_byok),
        ),
    )
    if (request.company_name or "").strip():
        cursor.execute(
            "UPDATE users SET company = ? WHERE id = ?",
            (request.company_name.strip(), current_user["id"]),
        )
    conn.commit()
    conn.close()

    return {"status": "success", "message": "Workspace profile saved successfully"}


@app.get("/api/settings/onboarding-status")
async def get_onboarding_status(current_user: Dict = Depends(get_current_user)):
    """Return setup checklist completion flags for external customers."""
    profile = _get_workspace_profile(current_user["id"])
    has_profile = bool((profile.get("value_proposition") or "").strip() or (profile.get("company_name") or "").strip())

    conn = sqlite3.connect(USERS_DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT email_mode, provider, from_email FROM email_settings WHERE user_id = ?", (current_user["id"],))
    email_row = cursor.fetchone()
    cursor.execute("SELECT COUNT(*) FROM pipeline_jobs WHERE user_id = ? AND status = 'completed'", (current_user["id"],))
    completed_jobs = cursor.fetchone()[0]
    conn.close()

    has_email = bool(email_row and (email_row[2] or email_row[1]))
    has_leads = completed_jobs > 0
    return {
        "status": "success",
        "steps": {
            "profile_configured": has_profile,
            "email_configured": has_email,
            "first_leads_generated": has_leads,
        },
        "completed_count": int(has_profile) + int(has_email) + int(has_leads),
        "total_steps": 3,
    }


def _display_name_from_email(email: str) -> str:
    local = (email or "").split("@", 1)[0]
    local = re.sub(r"\d+", " ", local)
    local = re.sub(r"[._\-]+", " ", local).strip()
    return " ".join(part.capitalize() for part in local.split())


def _sender_profile_for_user(current_user: Dict) -> Dict[str, str]:
    """Resolve clean sender identity and company offering context for generated outreach drafts."""
    workspace = _get_workspace_profile(current_user["id"])
    sender_name = (current_user.get("full_name") or "").strip()
    sender_company = (
        workspace.get("company_name")
        or current_user.get("company")
        or os.getenv("SENDER_COMPANY")
        or os.getenv("COMPANY_NAME")
        or ""
    ).strip()
    from_email = current_user.get("email") or ""

    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            "SELECT from_name, from_email FROM email_settings WHERE user_id = ?",
            (current_user["id"],),
        )
        settings = cursor.fetchone()
        conn.close()
        if settings:
            sender_name = (settings["from_name"] or sender_name or "").strip()
            from_email = settings["from_email"] or from_email
    except Exception:
        pass

    if not sender_name:
        sender_name = _display_name_from_email(from_email) or "Sales Team"
    if sender_company.lower() in {"our company", "company", "n/a", "none", "null"}:
        sender_company = ""
    return {
        "sender_name": sender_name,
        "sender_company": sender_company,
        "value_proposition": (workspace.get("value_proposition") or "").strip(),
        "booking_link": (workspace.get("booking_link") or "").strip(),
        "engagement_model": (workspace.get("engagement_model") or "custom_engineering").strip(),
    }

@app.post("/api/leads/{lead_id}/send-email")
async def send_email_to_lead(
    lead_id: int,
    request: SendEmailRequest,
    current_user: Dict = Depends(get_current_user)
):
    """Send email to a specific lead"""
    try:
        # Get lead details (scoped to tenant if user_id is present)
        leads = database.get_leads_by_status()
        lead = next((l for l in leads if l.get('id') == lead_id), None)
        
        if not lead or not lead.get('email'):
            raise HTTPException(status_code=404, detail="Lead not found or no email available")
        if lead.get("user_id") is not None and int(lead["user_id"]) != int(current_user["id"]) and current_user.get("role") != "admin":
            raise HTTPException(status_code=404, detail="Lead not found")

        suppressed, sup_reason = app_governance.is_email_suppressed(lead["email"], user_id=current_user["id"])
        if suppressed:
            raise HTTPException(status_code=403, detail=f"Recipient is on the Do-Not-Contact suppression list ({sup_reason})")

        try:
            app_governance.check_send_quota_or_raise(current_user["id"], count=1)
        except PermissionError as quota_err:
            raise HTTPException(status_code=429, detail=str(quota_err))
        
        # Get email settings
        conn = sqlite3.connect(USERS_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM email_settings WHERE user_id = ?",
            (current_user['id'],)
        )
        settings_row = cursor.fetchone()
        conn.close()
        
        if not settings_row:
            raise HTTPException(status_code=400, detail="Email not configured. Please configure email settings first.")
        
        # Prepare email content
        import smtplib
        from email.mime.text import MIMEText
        from email.mime.multipart import MIMEMultipart
        import requests
        import json
        
        subject = re.sub(r"[\r\n]+", " ", str(request.subject or lead.get('email_subject', 'Following up'))).strip()[:200]
        body = request.body or lead.get('email_body', 'Hello!')
        from_email = settings_row['from_email']
        from_name = settings_row['from_name'] or from_email
        unsubscribe_hdr = f"<mailto:{from_email}?subject=unsubscribe>"
        
        # Send based on email mode
        if settings_row['email_mode'] == 'company_domain':
            # Use centralized SendGrid
            company_sendgrid_key = os.getenv('COMPANY_SENDGRID_API_KEY')
            if not company_sendgrid_key or company_sendgrid_key == 'your_sendgrid_api_key_here':
                raise HTTPException(status_code=500, detail="Company SendGrid not configured. Contact admin.")
            
            response = requests.post(
                'https://api.sendgrid.com/v3/mail/send',
                headers={
                    'Authorization': f'Bearer {company_sendgrid_key}',
                    'Content-Type': 'application/json'
                },
                json={
                    'personalizations': [{'to': [{'email': lead['email']}]}],
                    'from': {'email': from_email, 'name': from_name},
                    'subject': subject,
                    'headers': {'List-Unsubscribe': unsubscribe_hdr},
                    'content': [{'type': 'text/html', 'value': body}]
                },
                timeout=15
            )
            if response.status_code not in [200, 202]:
                raise Exception(f"SendGrid error: {response.text}")
        
        else:
            # Personal email mode - use user's configured provider
            config = _decrypt_email_config(settings_row['config'])
            
            msg = MIMEMultipart('alternative')
            msg['Subject'] = subject
            msg['From'] = f"{from_name} <{from_email}>"
            msg['To'] = lead['email']
            if from_email:
                msg['List-Unsubscribe'] = unsubscribe_hdr
            html_part = MIMEText(body, 'html')
            msg.attach(html_part)
            
            if settings_row['provider'] == 'gmail':
                with smtplib.SMTP('smtp.gmail.com', 587, timeout=20) as server:
                    server.starttls()
                    server.login(from_email, config['gmail_app_password'])
                    server.send_message(msg)
            
            elif settings_row['provider'] == 'smtp':
                with smtplib.SMTP(config['smtp_host'], int(config.get('smtp_port') or 587), timeout=20) as server:
                    server.starttls()
                    server.login(config['smtp_username'], config['smtp_password'])
                    server.send_message(msg)
            
            elif settings_row['provider'] == 'sendgrid':
                response = requests.post(
                    'https://api.sendgrid.com/v3/mail/send',
                    headers={
                        'Authorization': f'Bearer {config["sendgrid_api_key"]}',
                        'Content-Type': 'application/json'
                    },
                    json={
                        'personalizations': [{'to': [{'email': lead['email']}]}],
                        'from': {'email': from_email, 'name': from_name},
                        'subject': subject,
                        'headers': {'List-Unsubscribe': unsubscribe_hdr},
                        'content': [{'type': 'text/html', 'value': body}]
                    },
                    timeout=15
                )
                if response.status_code not in [200, 202]:
                    raise Exception(f"SendGrid error: {response.text}")
        
        # Update lead status and usage ledger
        database.update_lead(lead_id, {'status': 'email_sent'})
        app_governance.record_api_usage(user_id=current_user['id'], endpoint='email_send', cost=0.0)
        app_governance.log_governance_event(
            user_id=current_user['id'],
            action='email_sent',
            resource_type='lead',
            resource_id=str(lead_id),
            details={'to': lead['email']},
        )
        try:
            subscription_manager.track_email_usage(current_user['id'], 1)
        except Exception:
            pass
        
        logger.info(f"Email sent to lead {lead_id}")
        return {"message": "Email sent successfully"}
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Send email error: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to send email: {str(e)}")


# ==================== COMPLETED PIPELINE LEAD HISTORY ====================

@app.get("/api/leads/verified")
async def get_verified_leads_from_job_history(
    current_user: Dict = Depends(get_current_user)
):
    """Get Pipeline 1 leads from completed runs and legacy saved records."""
    try:
        job_leads = _completed_job_leads_for_user(current_user["id"], "pipeline1")
        legacy_leads = []
        for lead in _safe_legacy_leads_by_pipeline_source("pipeline1"):
            card = _legacy_lead_to_card(lead, "Web Research")
            decision_maker = card.get("decision_maker") if isinstance(card.get("decision_maker"), dict) else {}
            if _pipeline1_email_matches_name(decision_maker.get("name") or "", decision_maker.get("email") or ""):
                legacy_leads.append(card)
        lead_responses = _dedupe_lead_cards(job_leads + legacy_leads)
        return {
            "total": len(lead_responses),
            "pipeline": "pipeline1",
            "leads": lead_responses
        }
    except Exception as e:
        logger.error(f"Get verified leads error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch verified leads")


@app.get("/api/leads/volume")
@app.get("/api/leads/all")
async def get_volume_leads_pipeline2_from_job_history(
    current_user: Dict = Depends(get_current_user)
):
    """Get Pipeline 2 leads from completed runs and legacy saved records."""
    try:
        job_leads = _completed_job_leads_for_user(current_user["id"], "pipeline2")
        legacy_leads = [
            {
                **_legacy_lead_to_card(lead, "Apollo Direct"),
                "batch_info": f"Batch {getattr(lead, 'batch_number', 'N/A')}"
            }
            for lead in _safe_legacy_leads_by_pipeline_source("pipeline2")
        ]
        lead_responses = _dedupe_lead_cards(job_leads + legacy_leads)
        return {
            "total": len(lead_responses),
            "pipeline": "pipeline2",
            "leads": lead_responses
        }
    except Exception as e:
        logger.error(f"Get volume leads error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch volume leads")


@app.get("/api/leads/pipeline3")
async def get_pipeline3_leads_from_job_history(
    current_user: Dict = Depends(get_current_user)
):
    """Get Pipeline 3 leads from completed intent runs."""
    try:
        job_leads = _completed_job_leads_for_user(current_user["id"], "pipeline3")
        return {
            "total": len(job_leads),
            "pipeline": "pipeline3",
            "leads": _dedupe_lead_cards(job_leads)
        }
    except Exception as e:
        logger.error(f"Get Pipeline 3 leads error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch Pipeline 3 leads")


# ==================== DUAL PIPELINE ENDPOINTS ====================

@app.get("/api/legacy/leads/verified")
async def get_verified_leads(
    current_user: Dict = Depends(get_current_user)
):
    """Get leads from Pipeline 1 (Verified Leads tab)"""
    try:
        leads = _safe_legacy_leads_by_pipeline_source("pipeline1")
        
        lead_responses = []
        for lead in leads:
            lead_responses.append({
                "id": lead.id,
                "company_name": lead.company_name,
                "decision_maker": lead.decision_maker,
                "status": lead.status,
                "priority_score": lead.priority_score,
                "source": "🌐 Web Research",
                "email_sent": lead.status == "sent"
            })
        
        return {
            "total": len(lead_responses),
            "pipeline": "pipeline1",
            "leads": lead_responses
        }
        
    except Exception as e:
        logger.error(f"Get verified leads error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch verified leads")


@app.get("/api/legacy/leads/all")
async def get_all_leads_pipeline2(
    current_user: Dict = Depends(get_current_user)
):
    """Get leads from Pipeline 2 (Volume Leads tab)."""
    try:
        leads = _safe_legacy_leads_by_pipeline_source("pipeline2")
        
        lead_responses = []
        for lead in leads:
            lead_responses.append({
                "id": lead.id,
                "company_name": lead.company_name,
                "decision_maker": lead.decision_maker,
                "status": lead.status,
                "source": "🔷 Apollo Direct",
                "batch_info": f"Batch {getattr(lead, 'batch_number', 'N/A')}"
            })
        
        return {
            "total": len(lead_responses),
            "pipeline": "pipeline2",
            "leads": lead_responses
        }
        
    except Exception as e:
        logger.error(f"Get all leads error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch all leads")


@app.get("/api/queue/status")
async def get_queue_status(
    current_user: Dict = Depends(get_current_user)
):
    """Get email queue status"""
    try:
        from datetime import datetime, timedelta
        
        # Get queue stats for next 7 days
        queue_stats = {
            "total_queued": 0,
            "daily_breakdown": []
        }
        
        for day_offset in range(7):
            send_date = (datetime.now() + timedelta(days=day_offset)).strftime("%Y-%m-%d")
            queued_emails = database.get_queued_emails_for_date(send_date)
            
            if queued_emails:
                queue_stats["daily_breakdown"].append({
                    "date": send_date,
                    "queued": len(queued_emails),
                    "status": "pending"
                })
                queue_stats["total_queued"] += len(queued_emails)
        
        return {
            "status": "success",
            "queue_status": queue_stats,
            "batch_size": 50,
            "estimated_daily_send": min(50, queue_stats["total_queued"])
        }
        
    except Exception as e:
        logger.error(f"Queue status error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch queue status")


@app.get("/api/schedule/batches")
async def get_batch_schedule(
    current_user: Dict = Depends(get_current_user)
):
    """Get batch schedule for next 30 days"""
    try:
        from datetime import datetime, timedelta
        
        start_date = datetime.now().strftime("%Y-%m-%d")
        end_date = (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d")
        
        schedule = database.get_batch_schedule(start_date, end_date)
        
        return {
            "status": "success",
            "schedule": schedule,
            "total_batches": len(schedule),
            "total_emails_scheduled": sum(b.get('total_emails', 0) for b in schedule)
        }
        
    except Exception as e:
        logger.error(f"Get batch schedule error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch batch schedule")


@app.post("/api/schedule/send-daily")
async def trigger_daily_batch(
    scheduled_date: Optional[str] = None,
    current_user: Dict = Depends(get_current_user)
):
    """Trigger daily batch email sending"""
    try:
        if not OLD_SYSTEM_AVAILABLE or batch_scheduler is None:
            raise HTTPException(
                status_code=400,
                detail="Legacy batch scheduler is disabled. Use the Cadence Engine endpoints instead: POST /api/cadence/process-followups"
            )
        
        if not scheduled_date:
            scheduled_date = datetime.now().strftime("%Y-%m-%d")
        
        result = await batch_scheduler.send_daily_batch(scheduled_date)
        
        return {
            "status": "success",
            "batch_result": result
        }
        
    except Exception as e:
        logger.error(f"Daily batch send error: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to send daily batch: {str(e)}")


@app.get("/api/pipeline/status")
async def get_pipeline_status_from_job_history(
    current_user: Dict = Depends(get_current_user)
):
    """Get overall pipeline status and metrics using completed job history."""
    try:
        pipeline1_leads = _dedupe_lead_cards(
            _completed_job_leads_for_user(current_user["id"], "pipeline1")
            + [
                _legacy_lead_to_card(lead, "Web Research")
                for lead in _safe_legacy_leads_by_pipeline_source("pipeline1")
            ]
        )
        pipeline2_leads = _dedupe_lead_cards(
            _completed_job_leads_for_user(current_user["id"], "pipeline2")
            + [
                _legacy_lead_to_card(lead, "Apollo Direct")
                for lead in _safe_legacy_leads_by_pipeline_source("pipeline2")
            ]
        )
        pipeline3_leads = _dedupe_lead_cards(
            _completed_job_leads_for_user(current_user["id"], "pipeline3")
        )

        pipeline1_sent = sum(1 for lead in pipeline1_leads if lead.get("email_sent"))
        pipeline2_queued = sum(1 for lead in pipeline2_leads if lead.get("status") == "queued")
        batch_count = len(database.get_batch_schedule(
            datetime.now().strftime("%Y-%m-%d"),
            (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d")
        ))

        return {
            "status": "success",
            "pipeline1": {
                "name": "Quality (Verified Leads)",
                "total_leads": len(pipeline1_leads),
                "emails_sent": pipeline1_sent,
                "quality_score": "90%"
            },
            "pipeline2": {
                "name": "Volume Leads",
                "total_leads": len(pipeline2_leads),
                "emails_queued": pipeline2_queued,
                "batches_scheduled": batch_count
            },
            "pipeline3": {
                "name": "Intent Leads",
                "total_leads": len(pipeline3_leads)
            },
            "combined_metrics": {
                "total_leads": len(pipeline1_leads) + len(pipeline2_leads) + len(pipeline3_leads),
                "total_emails_processed": pipeline1_sent + pipeline2_queued
            }
        }
    except Exception as e:
        logger.error(f"Pipeline status error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch pipeline status")


@app.get("/api/legacy/pipeline/status")
async def get_pipeline_status(
    current_user: Dict = Depends(get_current_user)
):
    """Get overall pipeline status and metrics"""
    try:
        pipeline1_leads = _safe_legacy_leads_by_pipeline_source("pipeline1")
        pipeline2_leads = _safe_legacy_leads_by_pipeline_source("pipeline2")
        
        # Count emails sent
        pipeline1_sent = sum(1 for lead in pipeline1_leads if lead.status == "sent")
        pipeline2_queued = sum(1 for lead in pipeline2_leads if lead.status == "queued")
        
        return {
            "status": "success",
            "pipeline1": {
                "name": "Quality (Verified Leads)",
                "total_leads": len(pipeline1_leads),
                "emails_sent": pipeline1_sent,
                "quality_score": "90%"
            },
            "pipeline2": {
                "name": "Volume Leads",
                "total_leads": len(pipeline2_leads),
                "emails_queued": pipeline2_queued,
                "batches_scheduled": len(database.get_batch_schedule(
                    datetime.now().strftime("%Y-%m-%d"),
                    (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d")
                ))
            },
            "combined_metrics": {
                "total_leads": len(pipeline1_leads) + len(pipeline2_leads),
                "total_emails_processed": pipeline1_sent + pipeline2_queued
            }
        }
        
    except Exception as e:
        logger.error(f"Pipeline status error: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch pipeline status")


# ==================== LEAD RESERVATION SYSTEM ====================

# Pydantic models for reservation system
class PreFlightCheckRequest(BaseModel):
    topic: str
    domains: str
    locations: str
    titles: str
    num_leads: int = 10
    company_size: Optional[str] = None

class PreFlightCheckResponse(BaseModel):
    can_proceed: bool
    reason: str
    icp_collision: bool
    collision_customers: int
    recommended_offset: int
    estimated_available_leads: int
    assigned_domain: Optional[str]
    warnings: List[str]

class ReserveLeadsRequest(BaseModel):
    leads: List[Dict]
    icp_params: Optional[Dict] = None
    pipeline_source: str = "pipeline1"

class DomainAddRequest(BaseModel):
    domain: str
    daily_limit: int = 100

@app.post("/api/reservation/pre-flight", response_model=PreFlightCheckResponse)
async def pre_flight_check(
    request: PreFlightCheckRequest,
    user: Dict = Depends(get_current_user)
):
    """
    CRITICAL: Call this BEFORE running any pipeline.
    
    Checks:
    - ICP collision with other customers
    - Available leads estimate
    - Recommended page offset
    - Domain availability
    
    This prevents wasting API credits on duplicate leads!
    """
    try:
        customer_id = f"user_{user['id']}"
        
        result = check_leads_before_pipeline(
            customer_id=customer_id,
            icp_params={
                "topic": request.topic,
                "domains": request.domains,
                "locations": request.locations,
                "titles": request.titles,
                "company_size": request.company_size
            },
            num_leads=request.num_leads
        )
        
        logger.info(f"Pre-flight check for {customer_id}: can_proceed={result['can_proceed']}")
        return PreFlightCheckResponse(**result)
        
    except Exception as e:
        logger.error(f"Pre-flight check error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/reservation/reserve-leads")
async def reserve_leads(
    request: ReserveLeadsRequest,
    user: Dict = Depends(get_current_user)
):
    """
    Reserve leads after pipeline completion.
    
    Call this after generating leads to:
    - Lock emails for 30 days
    - Prevent other customers from getting same leads
    """
    try:
        customer_id = f"user_{user['id']}"
        
        result = reserve_leads_after_pipeline(
            customer_id=customer_id,
            leads=request.leads,
            icp_params=request.icp_params,
            pipeline_source=request.pipeline_source
        )
        
        logger.info(f"Reserved {result['reserved_count']} leads for {customer_id}")
        
        return {
            "status": "success",
            "reserved_count": result["reserved_count"],
            "skipped_count": result["skipped_count"],
            "message": f"Reserved {result['reserved_count']} leads. {result['skipped_count']} already reserved by others."
        }
        
    except Exception as e:
        logger.error(f"Reserve leads error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/reservation/my-reservations")
async def get_my_reservations(
    user: Dict = Depends(get_current_user)
):
    """Get all leads reserved by current user"""
    try:
        customer_id = f"user_{user['id']}"
        lrs = LeadReservationSystem()
        
        reservations = lrs.get_customer_reservations(customer_id, active_only=True)
        
        return {
            "status": "success",
            "customer_id": customer_id,
            "active_reservations": len(reservations),
            "reservations": reservations
        }
        
    except Exception as e:
        logger.error(f"Get reservations error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/reservation/check-email/{email}")
async def check_email_availability(
    email: str,
    user: Dict = Depends(get_current_user)
):
    """Check if a specific email is available for reservation"""
    try:
        customer_id = f"user_{user['id']}"
        lrs = LeadReservationSystem()
        
        is_available, reserved_by = lrs.is_email_available(email, customer_id)
        
        return {
            "email": email,
            "is_available": is_available,
            "reserved_by": reserved_by if not is_available else None,
            "message": "Available" if is_available else f"Reserved by another customer"
        }
        
    except Exception as e:
        logger.error(f"Check email error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/reservation/icp-recommendations")
async def get_icp_recommendations(
    topic: str,
    domains: str,
    locations: str,
    titles: str,
    user: Dict = Depends(get_current_user)
):
    """
    Get ICP recommendations to avoid collision.
    
    Returns suggested alternative locations, titles, etc.
    """
    try:
        lrs = LeadReservationSystem()
        
        icp = ICPParams(
            topic=topic,
            domains=domains,
            locations=locations,
            titles=titles
        )
        
        recommendations = lrs.get_icp_recommendations(icp)
        
        return {
            "status": "success",
            **recommendations
        }
        
    except Exception as e:
        logger.error(f"ICP recommendations error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/reservation/my-domain")
async def get_my_domain(
    user: Dict = Depends(get_current_user)
):
    """Get the sending domain assigned to current user"""
    try:
        customer_id = f"user_{user['id']}"
        domain = get_customer_sending_domain(customer_id)
        
        if domain:
            lrs = LeadReservationSystem()
            can_send, remaining = lrs.check_domain_daily_limit(domain)
            
            return {
                "status": "success",
                "domain": domain,
                "can_send": can_send,
                "remaining_today": remaining
            }
        else:
            return {
                "status": "pending",
                "domain": None,
                "message": "No domain assigned yet. Will be assigned on first email send."
            }
        
    except Exception as e:
        logger.error(f"Get domain error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/reservation/stats")
async def get_reservation_stats(
    user: Dict = Depends(get_current_user)
):
    """Get reservation statistics for current user"""
    try:
        customer_id = f"user_{user['id']}"
        lrs = LeadReservationSystem()
        
        stats = lrs.get_reservation_stats(customer_id)
        
        return {
            "status": "success",
            "customer_id": customer_id,
            **stats
        }
        
    except Exception as e:
        logger.error(f"Get stats error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# Admin endpoints for domain management
@app.post("/api/admin/domain-pool/add")
async def add_domain_to_pool(
    request: DomainAddRequest,
    user: Dict = Depends(require_admin)
):
    """[Admin] Add a new domain to the pool"""
    try:
        lrs = LeadReservationSystem()
        success = lrs.add_domain_to_pool(request.domain, request.daily_limit)
        app_governance.log_governance_event(
            user_id=user["id"],
            action="admin_domain_pool_add",
            resource_type="domain_pool",
            resource_id=request.domain,
            outcome="allowed" if success else "duplicate",
        )
        
        if success:
            return {"status": "success", "message": f"Domain {request.domain} added to pool"}
        else:
            return {"status": "error", "message": f"Domain {request.domain} already exists"}
        
    except Exception as e:
        logger.error(f"Add domain error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/admin/domain-pool/status")
async def get_domain_pool_status(
    user: Dict = Depends(require_admin)
):
    """[Admin] Get status of all domains in pool"""
    try:
        lrs = LeadReservationSystem()
        domains = lrs.get_domain_pool_status()
        
        return {
            "status": "success",
            "total_domains": len(domains),
            "available": sum(1 for d in domains if d.get("status") == "available"),
            "assigned": sum(1 for d in domains if d.get("status") == "assigned"),
            "domains": domains
        }
        
    except Exception as e:
        logger.error(f"Domain pool status error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ==================== PIPELINE EXECUTION ENDPOINTS ====================

def update_job_status(job_id: str, status: str, progress: int = None, message: str = None, results: dict = None, error: str = None):
    """Update pipeline job status"""
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        cursor = conn.cursor()
        
        updates = []
        values = []
        
        if status:
            updates.append("status = ?")
            values.append(status)
        if progress is not None:
            updates.append("progress = ?")
            values.append(progress)
        if message:
            updates.append("progress_message = ?")
            values.append(message)
        if results:
            if status == 'completed':
                cursor.execute("SELECT config FROM pipeline_jobs WHERE id = ?", (job_id,))
                job = cursor.fetchone()
                job_config = _parse_job_config({"config": job[0]}) if job else {}
                results = _ensure_revenue_intelligence(results, job_config, job_id=job_id)
            updates.append("results = ?")
            values.append(json.dumps(results))
        if error:
            updates.append("error = ?")
            values.append(error)
        
        if status == 'running' and 'started_at' not in updates:
            updates.append("started_at = CURRENT_TIMESTAMP")
        elif status in ['completed', 'failed']:
            updates.append("completed_at = CURRENT_TIMESTAMP")
        
        values.append(job_id)
        
        query = f"UPDATE pipeline_jobs SET {', '.join(updates)} WHERE id = ?"
        cursor.execute(query, values)
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"Update job status error: {e}")

def _parse_job_config(job) -> Dict:
    """Safely parse a pipeline job's stored ICP configuration."""
    try:
        raw_config = job["config"] if isinstance(job, sqlite3.Row) else job.get("config")
        return json.loads(raw_config) if raw_config else {}
    except Exception:
        return {}

def _parse_job_results(job) -> Dict:
    """Safely parse a pipeline job's stored result JSON."""
    try:
        raw_results = job["results"] if isinstance(job, sqlite3.Row) else job.get("results")
        return json.loads(raw_results) if raw_results else {}
    except Exception:
        return {}


def _safe_legacy_leads_by_pipeline_source(pipeline_source: str) -> List[Any]:
    """Read legacy global leads only when explicitly enabled for single-tenant legacy mode."""
    if not INCLUDE_LEGACY_GLOBAL_LEADS:
        return []
    try:
        return database.get_leads_by_pipeline_source(pipeline_source)
    except Exception as exc:
        logger.debug(f"Legacy lead table unavailable for {pipeline_source}: {exc}")
        return []

def _ensure_company_intelligence(
    results: Dict,
    job_config: Optional[Dict] = None,
    job_id: Optional[str] = None,
) -> Dict:
    """Attach canonical company profiles to pipeline lead results."""
    if not results:
        return {}
    try:
        return enrich_results_with_company_intelligence(
            results,
            icp_config=job_config or {},
            job_id=job_id,
        )
    except Exception as exc:
        logger.warning(f"Company intelligence enrichment skipped: {exc}")
        return results


def _ensure_revenue_intelligence(
    results: Dict,
    job_config: Optional[Dict] = None,
    job_id: Optional[str] = None,
) -> Dict:
    """Attach company-aware revenue intelligence to a result payload."""
    if not results:
        return {}
    company_results = _ensure_company_intelligence(results, job_config, job_id)
    return attach_revenue_intelligence(company_results, icp_config=job_config or {})


def _lead_identity_key(lead: Dict[str, Any]) -> str:
    """Stable key used to dedupe lead cards across legacy DB and job history."""
    decision_maker = lead.get("decision_maker") if isinstance(lead.get("decision_maker"), dict) else {}
    email = (
        lead.get("email")
        or decision_maker.get("email")
        or ""
    )
    linkedin = (
        lead.get("linkedin_url")
        or decision_maker.get("linkedin_url")
        or ""
    )
    if email and str(email).upper() != "N/A":
        return f"email:{str(email).strip().lower()}"
    if linkedin and str(linkedin).upper() != "N/A":
        return f"linkedin:{str(linkedin).strip().lower().rstrip('/')}"
    name = lead.get("name") or decision_maker.get("name") or lead.get("contact_name") or ""
    company = lead.get("company") or lead.get("company_name") or ""
    return f"name_company:{str(name).strip().lower()}|{str(company).strip().lower()}"


def _pipeline1_email_matches_name(name: str, email: str) -> bool:
    if not name or not email or "@" not in email:
        return False
    local_part = email.split("@", 1)[0].lower()
    normalized_local = re.sub(r"[^a-z0-9]+", "", local_part)
    if normalized_local in {"admin", "careers", "contact", "hello", "hr", "info", "jobs", "sales", "support", "team"}:
        return False
    name_tokens = [
        token for token in re.findall(r"[a-z]+", name.lower())
        if token not in {"mr", "mrs", "ms", "dr"} and len(token) >= 2
    ]
    significant = [token for token in name_tokens if len(token) >= 3]
    if any(token in normalized_local for token in significant):
        return True
    if len(significant) >= 2:
        first, last = significant[0], significant[-1]
        return normalized_local in {f"{first[0]}{last}", f"{first}{last[0]}", f"{first[0]}{last[0]}"}
    return False


def _pipeline1_title_matches_config(title: str, job_config: Dict[str, Any]) -> bool:
    title_norm = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", str(title or "").lower())).strip()
    targets = [
        re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", part.lower())).strip()
        for part in re.split(r"[,;\n]+", str(job_config.get("titles") or ""))
        if part.strip()
    ]
    if not title_norm or not targets:
        return False

    for target in targets:
        if title_norm == target or target in title_norm:
            return True
        if ("ceo" in target or "chief executive" in target) and ("ceo" in title_norm or "chief executive" in title_norm):
            return True
        if "founder" in target and "founder" in title_norm:
            return True
        if ("chief digital" in target or target == "cdo") and ("cdo" in title_norm or ("chief" in title_norm and "digital" in title_norm)):
            return True

        target_is_revenue = any(term in target for term in ["sales", "revenue", "business development", "growth"])
        title_is_revenue = any(term in title_norm for term in ["sales", "revenue", "business development", "growth", "revops", "gtm"])
        target_is_senior = any(term in target for term in ["vp", "vice president", "director", "head", "chief"])
        title_is_senior = any(term in title_norm for term in ["vp", "vice president", "director", "head", "chief", "cro", "cmo"])
        if target_is_senior and title_is_senior and target_is_revenue and title_is_revenue:
            return True
    return False


def _pipeline1_job_lead_is_displayable(lead: Dict[str, Any], job_config: Dict[str, Any]) -> bool:
    name = str(lead.get("name") or lead.get("contact_name") or "").strip()
    email = str(lead.get("email") or "").strip()
    # All verified leads with name and valid email from completed jobs are displayable
    if not name or not email or "@" not in email:
        return False
    return True


def _dedupe_lead_cards(leads: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    deduped = []
    for lead in leads:
        key = _lead_identity_key(lead)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(lead)
    return deduped


def _score_for_lead_card(lead: Dict[str, Any]) -> float:
    raw = (
        lead.get("revenue_score")
        or lead.get("confidence_score")
        or lead.get("intent_score")
        or lead.get("score")
        or 0
    )
    try:
        score = float(raw)
    except (TypeError, ValueError):
        return 0
    return round(score * 100, 1) if 0 < score <= 1 else round(score, 1)


def _job_lead_to_card(job: sqlite3.Row, lead: Dict[str, Any], index: int) -> Dict[str, Any]:
    pipeline_type = job["pipeline_type"]
    company = lead.get("company")
    if isinstance(company, dict):
        company = company.get("name") or company.get("company_name")
    company = company or lead.get("company_name") or "N/A"
    email = lead.get("email") or "N/A"
    linkedin_url = lead.get("linkedin_url") or ""
    name = lead.get("name") or lead.get("contact_name") or "Contact not found"
    title = lead.get("title") or lead.get("contact_title") or ""
    score = _score_for_lead_card(lead)
    source_label = (
        "Pipeline 1 Completed Run" if pipeline_type.startswith("pipeline1")
        else "Pipeline 2 Completed Run" if pipeline_type.startswith("pipeline2")
        else "Pipeline 3 Completed Run"
    )

    return {
        "id": f"{job['id']}:{index}",
        "job_id": job["id"],
        "pipeline_type": pipeline_type,
        "company_name": company,
        "decision_maker": {
            "name": name,
            "title": title,
            "email": email,
            "linkedin_url": linkedin_url,
        },
        "contact_name": name,
        "contact_title": title,
        "email": email,
        "linkedin_url": linkedin_url,
        "status": lead.get("lead_status") or lead.get("lead_quality") or "generated",
        "priority_score": score,
        "revenue_score": lead.get("revenue_score", score),
        "revenue_tier": lead.get("revenue_tier") or lead.get("tier") or "",
        "lead_status": lead.get("lead_status") or lead.get("lead_quality") or "",
        "lead_quality": lead.get("lead_quality") or "",
        "intent_attribution": lead.get("intent_attribution") or "",
        "icp_title_match_type": lead.get("icp_title_match_type") or "",
        "original_signal_person": lead.get("original_signal_person") or "",
        "original_signal_title": lead.get("original_signal_title") or "",
        "original_signal_linkedin_url": lead.get("original_signal_linkedin_url") or "",
        "alternate_for_lead": lead.get("alternate_for_lead") or "",
        "company_domain": lead.get("company_domain") or "",
        "email_status": lead.get("email_status") or "",
        "intent_score": lead.get("intent_score", 0),
        "source": source_label,
        "signal_type": lead.get("signal_type") or lead.get("intent_level") or lead.get("engagement_type"),
        "signal_description": lead.get("signal_description") or lead.get("signals_found") or lead.get("evidence_url"),
        "icp_title_match_type": lead.get("icp_title_match_type"),
        "icp_context_match": lead.get("icp_context_match"),
        "icp_context_checks": lead.get("icp_context_checks"),
        "outreach_readiness": lead.get("outreach_readiness") or (lead.get("deal_brief") or {}).get("outreach_readiness") or "",
        "deal_brief": lead.get("deal_brief") or {},
        "freshness_tag": lead.get("freshness_tag") or "",
        "signal_age_days": lead.get("signal_age_days"),
        "buying_committee_role": lead.get("buying_committee_role") or "",
        "email_sent": False,
        "created_at": job["completed_at"] or job["created_at"],
    }


def _completed_job_leads_for_user(user_id: int, pipeline_type: str, limit: int = 300) -> List[Dict[str, Any]]:
    pipeline_type_aliases = {
        "pipeline1": ["pipeline1"],
        "pipeline2": ["pipeline2", "pipeline2_volume"],
        "pipeline3": ["pipeline3", "pipeline3_intent"],
    }
    pipeline_types = pipeline_type_aliases.get(pipeline_type, [pipeline_type])
    placeholders = ", ".join("?" for _ in pipeline_types)

    conn = sqlite3.connect(USERS_DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute(
        f"""
        SELECT id, pipeline_type, config, results, created_at, completed_at
        FROM pipeline_jobs
        WHERE user_id = ? AND pipeline_type IN ({placeholders}) AND status = 'completed' AND results IS NOT NULL
        ORDER BY COALESCE(completed_at, created_at) DESC
        LIMIT 50
        """,
        (user_id, *pipeline_types)
    )
    jobs = cursor.fetchall()
    conn.close()

    cards = []
    for job in jobs:
        job_config = _parse_job_config(job)
        results = _ensure_revenue_intelligence(_parse_job_results(job), job_config, job_id=job["id"])
        for index, lead in enumerate(results.get("leads", []) or []):
            if isinstance(lead, dict):
                if pipeline_type == "pipeline1" and not _pipeline1_job_lead_is_displayable(lead, job_config):
                    continue
                cards.append(_job_lead_to_card(job, lead, index))
                if len(cards) >= limit:
                    return cards
    return cards


def _legacy_lead_to_card(lead, source_label: str) -> Dict[str, Any]:
    decision_maker = lead.decision_maker if isinstance(lead.decision_maker, dict) else {}
    return {
        "id": lead.id,
        "company_name": lead.company_name,
        "decision_maker": decision_maker,
        "contact_name": decision_maker.get("name"),
        "contact_title": decision_maker.get("title"),
        "email": decision_maker.get("email"),
        "linkedin_url": decision_maker.get("linkedin_url"),
        "status": lead.status,
        "priority_score": lead.priority_score,
        "source": source_label,
        "email_sent": lead.status == "sent",
    }


def _csv_safe_value(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return value


def _flatten_lead_for_csv(lead: Dict[str, Any]) -> Dict[str, Any]:
    company = lead.get("company")
    company_profile = lead.get("company_profile") if isinstance(lead.get("company_profile"), dict) else {}
    company_intel = lead.get("company_intelligence") if isinstance(lead.get("company_intelligence"), dict) else {}
    if isinstance(company, dict):
        company_name = company.get("name") or company.get("company_name") or ""
        company_domain = company.get("domain") or company.get("primary_domain") or ""
        company_industry = company.get("industry") or ""
    else:
        company_name = company or lead.get("company_name") or ""
        company_domain = lead.get("company_domain") or lead.get("domain") or ""
        company_industry = lead.get("industry") or lead.get("company_industry") or ""
    company_domain = company_domain or company_profile.get("primary_domain") or ""
    company_industry = company_industry or company_profile.get("industry") or company_intel.get("industry") or ""

    row = {
        "name": lead.get("name") or lead.get("contact_name") or "",
        "title": lead.get("title") or lead.get("contact_title") or "",
        "company": company_name,
        "company_domain": company_domain,
        "industry": company_industry,
        "email": lead.get("email") or "",
        "linkedin_url": lead.get("linkedin_url") or "",
        "location": lead.get("location") or "",
        "pipeline": lead.get("pipeline") or lead.get("pipeline_source") or "",
        "revenue_score": lead.get("revenue_score") or lead.get("confidence_score") or lead.get("intent_score") or "",
        "revenue_tier": lead.get("revenue_tier") or lead.get("tier") or "",
        "next_best_action": lead.get("next_best_action") or "",
        "lead_status": lead.get("lead_status") or lead.get("lead_quality") or "",
        "intent_attribution": lead.get("intent_attribution") or "",
        "icp_title_match_type": lead.get("icp_title_match_type") or "",
        "original_signal_person": lead.get("original_signal_person") or "",
        "alternate_for_lead": lead.get("alternate_for_lead") or "",
        "intent_verified": lead.get("intent_verified") or "",
        "intent_score": lead.get("intent_score") or "",
        "signal_type": lead.get("signal_type") or "",
        "signal_description": lead.get("signal_description") or "",
        "evidence_url": lead.get("evidence_url") or "",
        "company_id": lead.get("company_id") or company_profile.get("id") or "",
        "company_description": company_profile.get("description") or company_intel.get("description") or "",
        "company_business_model": company_profile.get("business_model") or company_intel.get("business_model") or "",
        "company_technologies": company_profile.get("technologies") or company_intel.get("technologies") or [],
        "company_classifications": company_profile.get("classifications") or company_intel.get("classifications") or [],
        "company_signals": company_profile.get("signals") or company_intel.get("signals") or [],
        "company_confidence": company_profile.get("confidence") or company_intel.get("confidence") or "",
        "outreach_readiness": lead.get("outreach_readiness") or (lead.get("deal_brief") or {}).get("outreach_readiness") or "",
        "why_now_trigger": (lead.get("deal_brief") or {}).get("why_now_trigger") or "",
        "freshness_status": (lead.get("deal_brief") or {}).get("freshness_status") or lead.get("freshness_tag") or "",
        "recommended_pitch_hook": (lead.get("deal_brief") or {}).get("recommended_pitch_hook") or "",
    }
    for key, value in lead.items():
        row.setdefault(key, _csv_safe_value(value))
    return {key: _csv_safe_value(value) for key, value in row.items()}

def run_pipeline1_background(job_id: str, config: dict, user_id: int):
    """Background task for Pipeline 1 Verified wired through closed-loop AgenticRevenueHarness."""
    try:
        update_job_status(job_id, 'running', 0, '🚀 Starting Pipeline 1 Verified...')

        runner_path = Path(__file__).parent.parent / 'backend' / 'app' / 'pipeline1' / 'runner.py'
        spec = importlib.util.spec_from_file_location('pipeline1_runner', runner_path)
        runner_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner_module)
        run_pipeline = runner_module.run_pipeline

        icp_config = {
            'topic': config['topic'],
            'domains': config['domains'],
            'titles': config['titles'],
            'locations': config['locations'],
            'num_companies': config['num_companies']
        }

        def _extract_p1(lead, field, fallback_field=None):
            inner = lead.get('lead', {}) if isinstance(lead.get('lead'), dict) else {}
            return inner.get(field) or (lead.get(fallback_field or field)) or None

        def _recover_p1_linkedin_url(lead):
            linkedin_url = _extract_p1(lead, 'linkedin_url')
            if linkedin_url:
                return linkedin_url
            email = (_extract_p1(lead, 'email') or '').strip().lower()
            name = (_extract_p1(lead, 'name') or '').strip().lower()
            if not email and not name:
                return ''
            cache_path = Path(__file__).parent.parent / 'backend' / 'app' / 'pipeline1' / 'decision_makers' / 'api_cache.json'
            try:
                cache = json.loads(cache_path.read_text(encoding='utf-8')) if cache_path.exists() else {}
                for key, cached in (cache.get('apollo_people_match') or {}).items():
                    data = (cached or {}).get('data') or {}
                    if not isinstance(data, dict):
                        continue
                    cached_email = (data.get('email') or '').strip().lower()
                    if email and cached_email != email:
                        continue
                    payload = json.loads(key)
                    recovered = payload.get('linkedin_url') or data.get('linkedin_url')
                    if recovered:
                        return recovered
            except Exception:
                return ''
            return ''

        def _p1_executor(refined_icp: Dict[str, Any], attempt: int) -> Dict[str, Any]:
            pct = 20 if attempt == 0 else 55
            msg = '🔍 Running ICP critic & discovering buying signals...' if attempt == 0 else '♻️ Self-healing retry with refined ICP parameters...'
            update_job_status(job_id, 'running', pct, msg)
            result = run_pipeline(refined_icp, use_agent=False, min_send_threshold=0.45)
            if result.get('status') == 'auth_error':
                return {'status': 'auth_error', 'error': result.get('error') or 'Apollo authentication failed', 'leads': []}
            raw_leads = result.get('qualified_leads', []) or []
            flat_leads = [{
                'name': _extract_p1(lead, 'name') or 'N/A',
                'title': _extract_p1(lead, 'title') or 'N/A',
                'company': _extract_p1(lead, 'company_name', 'company_name') or 'N/A',
                'company_domain': _extract_p1(lead, 'company_domain') or _extract_p1(lead, 'website') or '',
                'industry': _extract_p1(lead, 'industry') or _extract_p1(lead, 'company_industry') or '',
                'company_description': _extract_p1(lead, 'company_description') or '',
                'company_raw_evidence': _extract_p1(lead, 'company_raw_evidence') or '',
                'email': _extract_p1(lead, 'email') or 'N/A',
                'linkedin_url': _recover_p1_linkedin_url(lead),
                'confidence_score': lead.get('confidence_score', 0),
                'tier': lead.get('tier', 'BRONZE'),
                'lead_quality': lead.get('lead_quality') or ('SEND_READY' if lead.get('should_send') else 'ASSISTED_REVIEW'),
                'intent_verified': bool(_extract_p1(lead, 'intent_verified')),
                'lead_status': _extract_p1(lead, 'lead_status') or 'assisted_review',
                'signal_type': _extract_p1(lead, 'signal_type') or None,
                'signal_description': _extract_p1(lead, 'signal_description') or None,
                'signal_date': _extract_p1(lead, 'signal_date') or _extract_p1(lead, 'published_at') or None,
                'evidence_url': _extract_p1(lead, 'evidence_url') or _extract_p1(lead, 'signal_evidence_url') or None,
                'validation_status': _extract_p1(lead, 'validation_status') or None,
                'icp_title_match_type': lead.get('icp_title_match_type') or _extract_p1(lead, 'icp_title_match_type') or None,
                'icp_context_match': bool(lead.get('icp_context_match') or _extract_p1(lead, 'icp_context_match')),
                'icp_context_checks': lead.get('icp_context_checks') or {},
                'location': _extract_p1(lead, 'location') or None,
                'buying_committee_role': lead.get('buying_committee_role') or ('economic_buyer' if any(k in (_extract_p1(lead, 'title') or '').lower() for k in ['ceo', 'founder', 'vp', 'cro', 'cmo', 'cto', 'president', 'owner', 'director']) else 'initiator'),
                'committee_pitch_angle': lead.get('committee_pitch_angle') or 'Executive ROI & Operational Throughput'
            } for lead in raw_leads]
            return {
                'status': 'completed',
                'statistics': result.get('stats', {}),
                'tier_breakdown': result.get('tier_breakdown', {}),
                'leads': flat_leads,
            }

        harness = AgenticRevenueHarness(
            max_retries=1,
            verify_live_dns=os.getenv("VERIFY_LIVE_DNS", "false").lower() in {"1", "true", "yes"},
        )
        harness_out = harness.run(
            pipeline_type="pipeline1",
            icp_config=icp_config,
            executor_fn=_p1_executor,
            user_id=user_id,
        )
        if harness_out.get('status') == 'auth_error':
            error_msg = harness_out.get('error') or 'Apollo authentication failed'
            update_job_status(job_id, 'failed', 0, f'Pipeline 1 failed: {error_msg}', error=error_msg)
            return

        update_job_status(job_id, 'running', 85, '✅ Verifying freshness & generating Deal Briefs...')
        verified_leads = harness_out.get('leads', []) or []
        formatted_results = {
            'pipeline': 'pipeline1',
            'total_leads': len(verified_leads),
            'statistics': harness_out.get('statistics', {}),
            'tier_breakdown': harness_out.get('tier_breakdown', {}),
            'refined_icp': harness_out.get('refined_icp', {}),
            'agentic_audit': harness_out.get('agentic_audit', {}),
            'telemetry': harness_out.get('telemetry', {}),
            'leads': verified_leads,
        }
        formatted_results = attach_revenue_intelligence(formatted_results, icp_config=config)
        try:
            if verified_leads:
                reserve_leads_after_pipeline(str(user_id), verified_leads, icp_params=config, pipeline_source="pipeline1")
        except Exception as res_err:
            logger.debug(f"Lead reservation skipped on P1: {res_err}")

        app_governance.record_api_usage(user_id=user_id, endpoint="pipeline1_complete", cost=0.0)
        app_governance.log_governance_event(
            user_id=user_id,
            action="pipeline1_completed",
            resource_type="job",
            resource_id=job_id,
            details={"leads_count": len(verified_leads), "retries": (harness_out.get("agentic_audit") or {}).get("retries_executed", 0)},
        )
        update_job_status(job_id, 'completed', 100, f'✅ Pipeline 1 Complete! Found {len(verified_leads)} verified business-bringing prospects', formatted_results)

    except Exception as e:
        error_msg = f"Pipeline 1 Error: {str(e)}\n{traceback.format_exc()}"
        logger.error(error_msg)
        update_job_status(job_id, 'failed', 0, '❌ Pipeline 1 failed', error=error_msg)


def run_pipeline2_background(job_id: str, config: dict, user_id: int):
    """Background task for Pipeline 2 Volume wired through closed-loop AgenticRevenueHarness."""
    try:
        update_job_status(job_id, 'running', 0, '🚀 Starting Pipeline 2 Volume...')

        runner_path = Path(__file__).parent.parent / 'backend' / 'app' / 'pipeline2' / 'pipeline2_runner.py'
        spec = importlib.util.spec_from_file_location('pipeline2_runner', runner_path)
        runner_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner_module)
        run_pipeline2 = runner_module.run_pipeline2

        icp_inputs = {
            'domains': config['domains'],
            'titles': config['titles'],
            'locations': config['locations'],
            'num_leads': config['num_leads'],
            'verify_intent': config.get('verify_intent', False)
        }
        if config.get('topic'):
            icp_inputs['topic'] = config['topic']

        def _p2_executor(refined_icp: Dict[str, Any], attempt: int) -> Dict[str, Any]:
            pct = 25 if attempt == 0 else 55
            msg = '🔍 Searching Apollo for volume leads...' if attempt == 0 else '♻️ Self-healing retry with refined ICP parameters...'
            update_job_status(job_id, 'running', pct, msg)
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            result = loop.run_until_complete(run_pipeline2(refined_icp))
            loop.close()
            if result.get('status') in {'auth_error', 'error', 'failed'}:
                return {'status': result.get('status'), 'error': result.get('error') or 'Pipeline 2 did not return leads', 'leads': []}
            leads_data = result.get('leads', []) or []
            flat = [{
                'name': (getattr(lead.decision_maker, 'name', None) if hasattr(lead, 'decision_maker') else lead.get('name')) or 'N/A',
                'title': (getattr(lead.decision_maker, 'title', None) if hasattr(lead, 'decision_maker') else lead.get('title')) or 'N/A',
                'company': (
                    lead.company_name if hasattr(lead, 'company_name')
                    else (
                        lead.get('company', {}).get('name') if isinstance(lead.get('company'), dict)
                        else lead.get('company')
                    )
                ) or 'N/A',
                'company_domain': (
                    lead.get('company', {}).get('domain') if isinstance(lead, dict) and isinstance(lead.get('company'), dict)
                    else (lead.get('company_domain') if isinstance(lead, dict) else '')
                ) or '',
                'email': (getattr(lead.decision_maker, 'email', None) if hasattr(lead, 'decision_maker') else lead.get('email')) or 'N/A',
                'linkedin_url': (getattr(lead.decision_maker, 'linkedin_url', None) if hasattr(lead, 'decision_maker') else lead.get('linkedin_url')) or '',
                'industry': (
                    lead.industry if hasattr(lead, 'industry')
                    else (
                        lead.get('company', {}).get('industry') if isinstance(lead.get('company'), dict)
                        else lead.get('industry')
                    )
                ) or 'N/A',
                'company_size': (
                    lead.get('company', {}).get('size') if isinstance(lead, dict) and isinstance(lead.get('company'), dict)
                    else (lead.get('company_size') if isinstance(lead, dict) else '')
                ) or '',
                'location': lead.get('location') if isinstance(lead, dict) else None,
                'confidence_score': lead.get('confidence_score', 0) if isinstance(lead, dict) else 0,
                'intent_verified': lead.get('intent_verified', False) if isinstance(lead, dict) else False,
                'intent_score': lead.get('intent_score', 0) if isinstance(lead, dict) else 0,
                'signal_type': lead.get('signal_type') if isinstance(lead, dict) else None,
                'signal_description': lead.get('signal_description') if isinstance(lead, dict) else None,
                'evidence_url': lead.get('evidence_url') if isinstance(lead, dict) else None,
                'intent_source': lead.get('intent_source') if isinstance(lead, dict) else None,
                'buying_committee_role': (lead.get('buying_committee_role') if isinstance(lead, dict) else None) or 'economic_buyer',
                'committee_pitch_angle': (lead.get('committee_pitch_angle') if isinstance(lead, dict) else None) or 'icp_volume_outreach',
                'deliverability_tier': (lead.get('deliverability_tier') if isinstance(lead, dict) else None) or 'PLATINUM',
                'revenue_readiness_score': lead.get('revenue_readiness_score', 0) if isinstance(lead, dict) else 0,
                'revenue_tier': (lead.get('revenue_tier') if isinstance(lead, dict) else None) or 'GOLD',
                'account_penetration_status': (lead.get('account_penetration_status') if isinstance(lead, dict) else None) or 'SINGLE_THREADED_TARGET'
            } for lead in leads_data]
            return {
                'status': 'completed',
                'statistics': result.get('stats', {}),
                'accounts': result.get('accounts', []),
                'leads': flat,
            }

        harness = AgenticRevenueHarness(
            max_retries=1,
            verify_live_dns=os.getenv("VERIFY_LIVE_DNS", "false").lower() in {"1", "true", "yes"},
        )
        harness_out = harness.run(
            pipeline_type="pipeline2",
            icp_config=icp_inputs,
            executor_fn=_p2_executor,
            user_id=user_id,
        )
        if harness_out.get('status') in {'auth_error', 'error', 'failed'}:
            error_msg = harness_out.get('error') or 'Pipeline 2 did not return leads'
            update_job_status(job_id, 'failed', 0, f'Pipeline 2 failed: {error_msg}', error=error_msg)
            return

        update_job_status(job_id, 'running', 85, '✅ Verifying quality & generating Deal Briefs...')
        verified_leads = harness_out.get('leads', []) or []
        formatted_results = {
            'pipeline': 'pipeline2_volume',
            'total_leads': len(verified_leads),
            'statistics': harness_out.get('statistics', {}),
            'accounts': harness_out.get('accounts', []),
            'refined_icp': harness_out.get('refined_icp', {}),
            'agentic_audit': harness_out.get('agentic_audit', {}),
            'telemetry': harness_out.get('telemetry', {}),
            'leads': verified_leads,
        }
        formatted_results = attach_revenue_intelligence(formatted_results, icp_config=config)
        try:
            if verified_leads:
                reserve_leads_after_pipeline(str(user_id), verified_leads, icp_params=config, pipeline_source="pipeline2")
        except Exception as res_err:
            logger.debug(f"Lead reservation skipped on P2: {res_err}")

        app_governance.record_api_usage(user_id=user_id, endpoint="pipeline2_complete", cost=0.0)
        app_governance.log_governance_event(
            user_id=user_id,
            action="pipeline2_completed",
            resource_type="job",
            resource_id=job_id,
            details={"leads_count": len(verified_leads), "retries": (harness_out.get("agentic_audit") or {}).get("retries_executed", 0)},
        )
        update_job_status(job_id, 'completed', 100, f'✅ Pipeline 2 Complete! Found {len(verified_leads)} verified leads', formatted_results)
    except Exception as e:
        error_msg = f"Pipeline 2 Error: {str(e)}\n{traceback.format_exc()}"
        logger.error(error_msg)
        update_job_status(job_id, 'failed', 0, '❌ Pipeline 2 failed', error=error_msg)


def run_pipeline3_background(job_id: str, config: dict, user_id: int):
    """Background task for Pipeline 3 Intent wired through closed-loop AgenticRevenueHarness."""
    try:
        update_job_status(job_id, 'running', 0, '🚀 Starting Pipeline 3 Intent Discovery...')

        runner_path = Path(__file__).parent.parent / 'backend' / 'app' / 'pipeline3' / 'pipeline_runner.py'
        spec = importlib.util.spec_from_file_location('pipeline3_runner', runner_path)
        runner_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner_module)
        run_pipeline = runner_module.run_pipeline

        icp_inputs = {
            'topic': config['topic'],
            'domains': config['domains'],
            'titles': config['titles'],
            'locations': config['locations']
        }
        if config.get('num_leads'):
            icp_inputs['num_leads'] = config['num_leads']

        def _has_p3_value(value):
            text = str(value or "").strip()
            return bool(text and text.upper() != "N/A" and text.lower() not in {"none", "null", "unknown"})

        def _p3_contact_ready(lead):
            linkedin_url = str(lead.get("linkedin_url") or "").lower()
            has_profile = "linkedin.com/in/" in linkedin_url
            has_email = "@" in str(lead.get("email") or "") and str(lead.get("email")).upper() != "N/A"
            has_context = _has_p3_value(lead.get("title")) or _has_p3_value(lead.get("company"))
            is_alternate = str(lead.get("lead_status") or "") == "ACCOUNT_INTENT_ALT_CONTACT"
            if is_alternate:
                return _has_p3_value(lead.get("name")) and _has_p3_value(lead.get("company")) and (has_email or has_profile)
            return _has_p3_value(lead.get("name")) and has_profile and (has_email or has_context)

        def _p3_executor(refined_icp: Dict[str, Any], attempt: int) -> Dict[str, Any]:
            pct = 30 if attempt == 0 else 60
            msg = 'Collecting LinkedIn intent signals via Apify/SerpAPI...' if attempt == 0 else '♻️ Self-healing retry switching fallback collector / refined scope...'
            update_job_status(job_id, 'running', pct, msg)
            result = run_pipeline(refined_icp)
            result_details = result.get('results') or {}
            raw_leads = result.get('leads') or result_details.get('leads') or []
            search_coverage = result.get('search_coverage') or {}
            engagement_breakdown = result_details.get('engagement_breakdown') or {}

            review_signals = list(result.get("review_signals") or [])
            non_ready = [lead for lead in raw_leads if not _p3_contact_ready(lead)]
            if non_ready:
                review_signals.extend(non_ready)
            ready_leads = [lead for lead in raw_leads if _p3_contact_ready(lead)]

            flat = [{
                'name': lead.get('name', 'N/A'),
                'title': lead.get('title', 'N/A'),
                'company': lead.get('company', 'N/A'),
                'email': lead.get('email', 'N/A'),
                'linkedin_url': lead.get('linkedin_url', 'N/A'),
                'location': lead.get('location') or '',
                'intent_score': lead.get('intent_score', 0),
                'fit_score': lead.get('fit_score', 0),
                'revenue_score': lead.get('revenue_score', 0),
                'meeting_probability': lead.get('meeting_probability', 0),
                'recommended_action': lead.get('recommended_action', ''),
                'next_best_action': lead.get('next_best_action') or lead.get('recommended_action', ''),
                'unified_lead_id': lead.get('unified_lead_id', ''),
                'engagement_type': lead.get('engagement_type', 'N/A'),
                'signals_found': '; '.join(lead.get('signals_found', [])) if isinstance(lead.get('signals_found'), list) else str(lead.get('signals_found') or ''),
                'signal_date': lead.get('post_date') or lead.get('published_at') or lead.get('signal_date') or None,
                'lead_quality': lead.get('lead_quality') or lead.get('intent_level') or 'INTENT',
                'lead_status': lead.get('lead_status') or lead.get('lead_quality') or lead.get('intent_level') or 'INTENT',
                'intent_attribution': lead.get('intent_attribution', ''),
                'icp_title_match_type': lead.get('icp_title_match_type', ''),
                'buying_committee_role': lead.get('buying_committee_role', ''),
                'committee_pitch_angle': lead.get('committee_pitch_angle', ''),
                'committee_context': lead.get('committee_context', ''),
                'original_signal_person': lead.get('original_signal_person', ''),
                'original_signal_title': lead.get('original_signal_title', ''),
                'original_signal_linkedin_url': lead.get('original_signal_linkedin_url', ''),
                'alternate_for_lead': lead.get('alternate_for_lead', ''),
                'company_domain': lead.get('company_domain', ''),
                'email_status': lead.get('email_status', ''),
                'intent_level': lead.get('intent_level') or lead.get('priority') or '',
                'already_seen': lead.get('already_seen', False),
                'enrichment_status': lead.get('enrichment_status', ''),
                'evidence_url': lead.get('source_post', '')
            } for lead in ready_leads]

            return {
                'status': result.get('status', 'completed'),
                'summary': result.get('summary', 'Results ready'),
                'search_coverage': search_coverage,
                'engagement_breakdown': engagement_breakdown,
                'phase1_posts_count': result.get('phase1_posts_count', search_coverage.get('posts_scanned', 0)),
                'phase2_commenters_count': result.get('phase2_commenters_count', engagement_breakdown.get('commenters', 0)),
                'phase1_authors_count': result.get('phase1_authors_count', engagement_breakdown.get('authors', 0)),
                'phase1_posts': result.get('phase1_posts'),
                'phase2_commenters': result.get('phase2_commenters'),
                'review_signals': review_signals,
                'leads': flat,
            }

        harness = AgenticRevenueHarness(
            max_retries=1,
            verify_live_dns=os.getenv("VERIFY_LIVE_DNS", "false").lower() in {"1", "true", "yes"},
        )
        harness_out = harness.run(
            pipeline_type="pipeline3",
            icp_config=icp_inputs,
            executor_fn=_p3_executor,
            user_id=user_id,
        )
        update_job_status(job_id, 'running', 90, '✅ Verifying freshness & building Business-Bringing Deal Briefs...')
        verified_leads = harness_out.get('leads', []) or []
        review_signals = harness_out.get('review_signals') or []
        search_coverage = harness_out.get('search_coverage') or {}

        formatted_results = {
            'pipeline': 'pipeline3_intent',
            'status': harness_out.get('status', 'completed'),
            'summary': harness_out.get('summary', 'Results ready'),
            'statistics': {
                'posts_found': harness_out.get('phase1_posts_count', 0),
                'commenters_found': harness_out.get('phase2_commenters_count', 0),
                'authors_found': harness_out.get('phase1_authors_count', 0),
                'total_leads': len(verified_leads),
                'with_email': sum(1 for lead in verified_leads if '@' in str(lead.get('email') or '')),
                'collector': search_coverage.get('collector'),
                'review_signals': len(review_signals),
            },
            'refined_icp': harness_out.get('refined_icp', {}),
            'agentic_audit': harness_out.get('agentic_audit', {}),
            'telemetry': harness_out.get('telemetry', {}),
            'leads': verified_leads,
        }
        if harness_out.get('phase1_posts') is not None:
            formatted_results['phase1_posts'] = harness_out['phase1_posts']
        if harness_out.get('phase2_commenters') is not None:
            formatted_results['phase2_commenters'] = harness_out['phase2_commenters']
        if review_signals:
            formatted_results['review_signals'] = review_signals
            formatted_results['review_signals_count'] = len(review_signals)

        formatted_results = attach_revenue_intelligence(formatted_results, icp_config=config)
        try:
            if verified_leads:
                reserve_leads_after_pipeline(str(user_id), verified_leads, icp_params=config, pipeline_source="pipeline3")
        except Exception as res_err:
            logger.debug(f"Lead reservation skipped on P3: {res_err}")

        app_governance.record_api_usage(user_id=user_id, endpoint="pipeline3_complete", cost=0.0)
        app_governance.log_governance_event(
            user_id=user_id,
            action="pipeline3_completed",
            resource_type="job",
            resource_id=job_id,
            details={"leads_count": len(verified_leads), "retries": (harness_out.get("agentic_audit") or {}).get("retries_executed", 0)},
        )
        total_leads = len(formatted_results['leads'])
        update_job_status(job_id, 'completed', 100, f'✅ Pipeline 3 Complete! Found {total_leads} intent-based business-bringing prospects', formatted_results)

    except Exception as e:
        error_msg = f"Pipeline 3 Error: {str(e)}\n{traceback.format_exc()}"
        logger.error(error_msg)
        update_job_status(job_id, 'failed', 0, '❌ Pipeline 3 failed', error=error_msg)

def _apply_pipeline_guards(user: Dict[str, Any], pipeline_key: str, http_request: Optional[Request] = None) -> None:
    """Enforce rate limiting, concurrent job ceiling, and usage ledger accounting."""
    allowed, retry_after = app_security.rate_limiter.check(
        f"pipeline:{user['id']}", limit=20, window_seconds=600
    )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Pipeline trigger rate limit reached. Wait briefly before starting another run.",
            headers={"Retry-After": str(retry_after)},
        )
    max_jobs = int(os.getenv("MAX_CONCURRENT_PIPELINE_JOBS", "5"))
    can_run, active_count = app_governance.check_concurrent_pipeline_jobs(user["id"], max_active=max_jobs)
    if not can_run:
        raise HTTPException(
            status_code=429,
            detail=f"You already have {active_count} active pipeline jobs running (limit {max_jobs}). Please wait for completion.",
        )
    app_governance.record_api_usage(user_id=user["id"], endpoint=f"pipeline_start:{pipeline_key}", cost=0.0)
    app_governance.log_governance_event(
        user_id=user["id"],
        action="pipeline_started",
        resource_type="pipeline",
        resource_id=pipeline_key,
        request_id=getattr(getattr(http_request, "state", None), "request_id", "") if http_request else "",
    )


@app.post("/api/pipeline/verified", response_model=PipelineJobResponse)
async def execute_pipeline1(
    config: Pipeline1Config,
    http_request: Request,
    user: Dict = Depends(get_current_user)
):
    """Execute Pipeline 1 Verified - Quality leads with email verification"""
    try:
        _apply_pipeline_guards(user, "pipeline1", http_request)
        config_data = config.dict()
        config_data['titles'] = normalize_title_list(config_data.get('titles'))

        # Generate unique job ID
        job_id = f"p1_{uuid.uuid4().hex[:12]}"
        
        # Create job record
        conn = sqlite3.connect(USERS_DB_PATH)
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO pipeline_jobs (id, user_id, pipeline_type, config, status) VALUES (?, ?, ?, ?, ?)",
            (job_id, user['id'], 'pipeline1', json.dumps(config_data), 'queued')
        )
        conn.commit()
        conn.close()
        
        # Start background thread
        thread = threading.Thread(target=run_pipeline1_background, args=(job_id, config_data, user['id']))
        thread.daemon = True
        thread.start()
        
        logger.info(f"Pipeline 1 job {job_id} started for user {user['email']}")
        
        return PipelineJobResponse(
            job_id=job_id,
            pipeline_type='pipeline1',
            status='queued',
            message='Pipeline 1 Verified started. Check status for updates.'
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Execute Pipeline 1 error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/pipeline/volume", response_model=PipelineJobResponse)
async def execute_pipeline2(
    config: Pipeline2Config,
    http_request: Request,
    user: Dict = Depends(get_current_user)
):
    """Execute Pipeline 2 Volume - Apollo direct search for high volume"""
    try:
        if config.verify_intent and not (config.topic or "").strip():
            raise HTTPException(status_code=400, detail="Topic is required when Pipeline 2 intent verification is enabled")
        _apply_pipeline_guards(user, "pipeline2_volume", http_request)

        # Generate unique job ID
        job_id = f"p2_{uuid.uuid4().hex[:12]}"
        
        # Create job record
        conn = sqlite3.connect(USERS_DB_PATH)
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO pipeline_jobs (id, user_id, pipeline_type, config, status) VALUES (?, ?, ?, ?, ?)",
            (job_id, user['id'], 'pipeline2_volume', json.dumps(config.dict()), 'queued')
        )
        conn.commit()
        conn.close()
        
        # Start background thread
        thread = threading.Thread(target=run_pipeline2_background, args=(job_id, config.dict(), user['id']))
        thread.daemon = True
        thread.start()
        
        logger.info(f"Pipeline 2 job {job_id} started for user {user['email']}")
        
        return PipelineJobResponse(
            job_id=job_id,
            pipeline_type='pipeline2_volume',
            status='queued',
            message='Pipeline 2 Volume started. This may take 5-10 minutes for large volumes.'
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Execute Pipeline 2 error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/pipeline/intent", response_model=PipelineJobResponse)
async def execute_pipeline3(
    config: Pipeline3Config,
    http_request: Request,
    user: Dict = Depends(get_current_user)
):
    """Execute Pipeline 3 Intent - Intent-based discovery via LinkedIn engagement"""
    try:
        # Check subscription tier (Pipeline 3 requires BETA or higher)
        subscription_tier = user.get('subscription_tier', 'free')
        if subscription_tier not in ['beta', 'premium']:
            raise HTTPException(
                status_code=403,
                detail="Pipeline 3 requires BETA tier or higher. Please upgrade your subscription."
            )
        _apply_pipeline_guards(user, "pipeline3_intent", http_request)
        
        # Generate unique job ID
        job_id = f"p3_{uuid.uuid4().hex[:12]}"
        
        # Create job record
        conn = sqlite3.connect(USERS_DB_PATH)
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO pipeline_jobs (id, user_id, pipeline_type, config, status) VALUES (?, ?, ?, ?, ?)",
            (job_id, user['id'], 'pipeline3_intent', json.dumps(config.dict()), 'queued')
        )
        conn.commit()
        conn.close()
        
        # Start background thread
        thread = threading.Thread(target=run_pipeline3_background, args=(job_id, config.dict(), user['id']))
        thread.daemon = True
        thread.start()
        
        logger.info(f"Pipeline 3 job {job_id} started for user {user['email']}")
        
        return PipelineJobResponse(
            job_id=job_id,
            pipeline_type='pipeline3_intent',
            status='queued',
            message='Pipeline 3 Intent started. This uses Apify with SerpAPI fallback and may take 5-15 minutes.'
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Execute Pipeline 3 error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/leads/discover", response_model=PipelineJobResponse)
async def discover_company_aware_leads(
    request: LeadDiscoveryRequest,
    http_request: Request,
    user: Dict = Depends(get_current_user)
):
    """DOCX-compatible discovery endpoint backed by the existing three pipelines."""
    pipeline_type = (request.pipeline_type or "verified").strip().lower()
    try:
        if pipeline_type in {"verified", "pipeline1", "quality"}:
            return await execute_pipeline1(
                Pipeline1Config(
                    topic=request.topic,
                    domains=request.domains,
                    locations=request.locations,
                    titles=request.titles,
                    num_companies=max(1, min(int(request.num_companies or request.num_leads or 5), 10)),
                ),
                http_request=http_request,
                user=user,
            )
        if pipeline_type in {"volume", "pipeline2", "apollo"}:
            return await execute_pipeline2(
                Pipeline2Config(
                    topic=request.topic,
                    domains=request.domains,
                    locations=request.locations,
                    titles=request.titles,
                    num_leads=max(50, min(int(request.num_leads or 100), 500)),
                    verify_intent=request.verify_intent,
                ),
                http_request=http_request,
                user=user,
            )
        if pipeline_type in {"intent", "pipeline3", "linkedin"}:
            requested_leads = request.num_leads
            if requested_leads is not None:
                requested_leads = max(10, min(int(requested_leads), 100))
            return await execute_pipeline3(
                Pipeline3Config(
                    topic=request.topic,
                    domains=request.domains,
                    locations=request.locations,
                    titles=request.titles,
                    num_leads=requested_leads,
                ),
                http_request=http_request,
                user=user,
            )
        raise HTTPException(status_code=400, detail="pipeline_type must be verified, volume, or intent")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Company-aware lead discovery error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/leads/score")
async def score_company_aware_leads(
    request: LeadScoringRequest,
    user: Dict = Depends(get_current_user)
):
    """Score supplied lead records with company intelligence and revenue intelligence."""
    leads = request.leads if request.leads is not None else ([request.lead] if request.lead else [])
    leads = [lead for lead in leads if isinstance(lead, dict)]
    if not leads:
        raise HTTPException(status_code=400, detail="Provide lead or leads")
    try:
        results = _ensure_revenue_intelligence(
            {
                "pipeline": "manual_company_aware_scoring",
                "leads": leads,
            },
            request.icp_config or {},
            job_id=f"manual_score_user_{user['id']}",
        )
        return {
            "status": "success",
            "revenue_intelligence": results.get("revenue_intelligence", {}),
            "company_intelligence": results.get("company_intelligence", {}),
            "leads": results.get("leads", []),
        }
    except Exception as e:
        logger.error(f"Company-aware lead scoring error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/outreach/generate")
async def generate_company_aware_outreach(
    request: OutreachGenerateRequest,
    user: Dict = Depends(get_current_user)
):
    """Generate outreach using the existing email generator plus enriched company context."""
    try:
        enriched = _ensure_revenue_intelligence(
            {
                "pipeline": "manual_company_aware_outreach",
                "leads": [request.lead],
            },
            {"topic": request.icp_topic or ""},
            job_id=f"manual_outreach_user_{user['id']}",
        )
        lead = (enriched.get("leads") or [request.lead])[0]
        from backend.app.pipeline3.email_outreach import OutreachEmailGenerator

        draft = OutreachEmailGenerator().generate(lead, icp_topic=request.icp_topic or "")
        return {
            "status": "success",
            "lead": lead,
            "draft": draft,
        }
    except Exception as e:
        logger.error(f"Company-aware outreach generation error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/pipeline/status/{job_id}")
async def get_pipeline_job_status(
    job_id: str,
    user: Dict = Depends(get_current_user)
):
    """Get status of a pipeline job"""
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute(
            "SELECT * FROM pipeline_jobs WHERE id = ? AND user_id = ?",
            (job_id, user['id'])
        )
        job = cursor.fetchone()
        conn.close()
        
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        
        return {
            'job_id': job['id'],
            'pipeline_type': job['pipeline_type'],
            'status': job['status'],
            'progress': job['progress'],
            'progress_message': job['progress_message'],
            'error': job['error'],
            'created_at': job['created_at'],
            'started_at': job['started_at'],
            'completed_at': job['completed_at']
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Get pipeline status error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/pipeline/results/{job_id}")
async def get_pipeline_results(
    job_id: str,
    user: Dict = Depends(get_current_user)
):
    """Get results of a completed pipeline job"""
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute(
            "SELECT * FROM pipeline_jobs WHERE id = ? AND user_id = ?",
            (job_id, user['id'])
        )
        job = cursor.fetchone()
        conn.close()
        
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        
        if job['status'] != 'completed':
            return {
                'status': job['status'],
                'message': f"Job is {job['status']}. Results not available yet.",
                'progress': job['progress'],
                'progress_message': job['progress_message']
            }
        
        results = _ensure_revenue_intelligence(_parse_job_results(job), _parse_job_config(job), job_id=job["id"])
        
        return {
            'status': 'completed',
            'job_id': job['id'],
            'pipeline_type': job['pipeline_type'],
            'completed_at': job['completed_at'],
            'results': results
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Get pipeline results error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/leads/intent")
async def get_intent_leads(user: Dict = Depends(get_current_user)):
    """Return Pipeline 3 leads from the Unified Lead Graph."""
    try:
        from backend.app.revenue_intelligence.lead_graph import LeadGraphStore

        graph = LeadGraphStore().load()
        leads = [
            lead for lead in graph.values()
            if lead.get("source_pipeline") == "pipeline3"
        ]
        leads.sort(key=lambda item: item.get("revenue_score", 0), reverse=True)
        return {
            "total": len(leads),
            "leads": leads
        }
    except Exception as e:
        logger.error(f"Get intent leads error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/leads/{lead_id}/recommend-outreach")
async def recommend_lead_outreach(
    lead_id: str,
    user: Dict = Depends(get_current_user)
):
    """Return the next-best outreach recommendation for a Unified Lead Graph record."""
    try:
        from backend.app.revenue_intelligence.lead_graph import LeadGraphStore
        from backend.app.revenue_intelligence.meeting_agent import recommend_outreach

        graph = LeadGraphStore().load()
        lead = graph.get(lead_id)
        if not lead:
            raise HTTPException(status_code=404, detail="Lead not found")

        recommendation = recommend_outreach(lead)
        lead["recommended_action"] = recommendation
        LeadGraphStore().upsert_many([lead])
        return {
            "lead_id": lead_id,
            "recommended_action": recommendation,
            "meeting_probability": lead.get("meeting_probability", 0)
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Recommend outreach error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/revenue-intelligence/{job_id}")
async def get_revenue_intelligence(
    job_id: str,
    user: Dict = Depends(get_current_user)
):
    """Get unified revenue intelligence for a completed pipeline job."""
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM pipeline_jobs WHERE id = ? AND user_id = ?",
            (job_id, user['id'])
        )
        job = cursor.fetchone()
        conn.close()

        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        if job['status'] != 'completed':
            return {
                'status': job['status'],
                'message': f"Job is {job['status']}. Revenue intelligence is not available yet.",
                'progress': job['progress'],
                'progress_message': job['progress_message']
            }

        results = _ensure_revenue_intelligence(_parse_job_results(job), _parse_job_config(job), job_id=job["id"])
        return {
            'status': 'completed',
            'job_id': job['id'],
            'pipeline_type': job['pipeline_type'],
            'completed_at': job['completed_at'],
            'revenue_intelligence': results.get('revenue_intelligence', {}),
            'leads': results.get('leads', [])
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Get revenue intelligence error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/companies")
async def list_company_profiles(
    limit: int = 50,
    user: Dict = Depends(get_current_user)
):
    """List canonical company profiles generated by the tenant's pipeline runs."""
    try:
        store = CompanyIntelligenceStore()
        companies = (
            store.list_profiles(limit=limit)
            if user.get("role") == "admin"
            else store.list_profiles_for_user(user["id"], limit=limit)
        )
        return {
            "status": "success",
            "companies": companies,
        }
    except Exception as e:
        logger.error(f"List company profiles error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/companies/research")
async def research_company_profile(
    request: CompanyResearchRequest,
    user: Dict = Depends(get_current_user)
):
    """Create or refresh a company profile from supplied company evidence."""
    if not (request.name or request.domain):
        raise HTTPException(status_code=400, detail="Company name or domain is required")
    try:
        seed_lead = {
            "company": request.name or "",
            "company_name": request.name or "",
            "company_domain": request.domain or "",
            "industry": request.industry or "",
            "company_description": request.description or "",
            "location": request.location or "",
            "signal_type": "manual_company_research",
            "signal_description": request.description or f"Manual research seed for {request.name or request.domain}",
        }
        enriched = enrich_results_with_company_intelligence(
            {
                "pipeline": "company_research",
                "leads": [seed_lead],
            },
            icp_config={
                "topic": request.topic or "",
                "domains": request.industry or "",
                "locations": request.location or "",
            },
            user_id=user["id"],
        )
        lead = (enriched.get("leads") or [{}])[0]
        return {
            "status": "success",
            "company": lead.get("company_profile"),
            "company_intelligence": lead.get("company_intelligence"),
        }
    except Exception as e:
        logger.error(f"Research company profile error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


def _assert_company_access(store: CompanyIntelligenceStore, company_id: str, user: Dict[str, Any]) -> Dict[str, Any]:
    if user.get("role") != "admin" and not store.user_has_access(company_id, user["id"]):
        raise HTTPException(status_code=404, detail="Company profile not found")
    profile = store.get_profile(company_id)
    if not profile:
        raise HTTPException(status_code=404, detail="Company profile not found")
    return profile


@app.get("/api/companies/{company_id}")
async def get_company_profile(
    company_id: str,
    user: Dict = Depends(get_current_user)
):
    """Return a rich company profile with signals, contacts, sources, and classifications."""
    try:
        store = CompanyIntelligenceStore()
        profile = _assert_company_access(store, company_id, user)
        return {
            "status": "success",
            "company": profile,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Get company profile error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/companies/{company_id}/enrich")
async def refresh_company_profile(
    company_id: str,
    user: Dict = Depends(get_current_user)
):
    """Refresh a company profile from currently stored evidence."""
    try:
        store = CompanyIntelligenceStore()
        profile = _assert_company_access(store, company_id, user)
        signal_text = " ".join(
            str(signal.get("description") or "")
            for signal in profile.get("signals") or []
        )
        seed_lead = {
            "company": profile.get("name"),
            "company_name": profile.get("name"),
            "company_domain": profile.get("primary_domain"),
            "industry": profile.get("industry"),
            "company_description": profile.get("description"),
            "company_size": profile.get("employee_count"),
            "location": profile.get("location"),
            "signal_type": "profile_refresh",
            "signal_description": signal_text or profile.get("description") or "Refresh from existing company evidence",
        }
        enriched = enrich_results_with_company_intelligence(
            {"pipeline": "company_refresh", "leads": [seed_lead]},
            user_id=user["id"],
        )
        refreshed_id = ((enriched.get("leads") or [{}])[0].get("company_profile") or {}).get("id") or company_id
        refreshed = store.get_profile(refreshed_id)
        return {
            "status": "success",
            "refresh_mode": "stored_evidence",
            "company": refreshed,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Refresh company profile error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/companies/{company_id}/signals")
async def get_company_signals(
    company_id: str,
    user: Dict = Depends(get_current_user)
):
    """Return company-level intent and activity signals."""
    profile = _assert_company_access(CompanyIntelligenceStore(), company_id, user)
    return {
        "status": "success",
        "company_id": company_id,
        "signals": profile.get("signals", []),
    }


@app.get("/api/companies/{company_id}/contacts")
async def get_company_contacts(
    company_id: str,
    user: Dict = Depends(get_current_user)
):
    """Return contacts associated with a company profile."""
    profile = _assert_company_access(CompanyIntelligenceStore(), company_id, user)
    return {
        "status": "success",
        "company_id": company_id,
        "contacts": profile.get("contacts", []),
    }

@app.get("/api/pipeline/results/{job_id}/download/csv")
async def download_results_csv(
    job_id: str,
    user: Dict = Depends(get_current_user)
):
    """Download pipeline results as CSV"""
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute(
            "SELECT * FROM pipeline_jobs WHERE id = ? AND user_id = ?",
            (job_id, user['id'])
        )
        job = cursor.fetchone()
        conn.close()
        
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        
        if job['status'] != 'completed':
            raise HTTPException(status_code=400, detail="Job not completed yet")
        
        results = _ensure_revenue_intelligence(_parse_job_results(job), _parse_job_config(job), job_id=job["id"])
        leads = results.get('leads', [])
        
        if not leads:
            raise HTTPException(status_code=404, detail="No leads found in results")
        
        # Create CSV
        output = StringIO()

        csv_rows = [_flatten_lead_for_csv(lead) for lead in leads if isinstance(lead, dict)]

        # Get all unique keys from flattened leads
        fieldnames = set()
        for lead in csv_rows:
            fieldnames.update(lead.keys())
        fieldnames = sorted(list(fieldnames))
        
        writer = csv.DictWriter(output, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(csv_rows)
        
        csv_content = output.getvalue()
        output.close()

        export_dir = Path("exports") / "csv" / f"user_{user['id']}"
        export_dir.mkdir(parents=True, exist_ok=True)
        export_path = export_dir / f"{job_id}_leads.csv"
        export_path.write_text(csv_content, encoding="utf-8")
        
        return Response(
            content=csv_content,
            media_type='text/csv',
            headers={
                'Content-Disposition': f'attachment; filename="{job_id}_leads.csv"',
                'X-CSV-Path': str(export_path)
            }
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Download CSV error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/pipeline/jobs")
async def get_user_pipeline_jobs(
    user: Dict = Depends(get_current_user),
    limit: int = 20
):
    """Get all pipeline jobs for current user"""
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute(
            "SELECT id, pipeline_type, status, progress, progress_message, created_at, completed_at FROM pipeline_jobs WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
            (user['id'], limit)
        )
        jobs = cursor.fetchall()
        conn.close()
        
        return {
            'jobs': [dict(job) for job in jobs]
        }
        
    except Exception as e:
        logger.error(f"Get pipeline jobs error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ==================== AUTONOMOUS WORKFLOW ENDPOINTS ====================

def _workflow_public_base(http_request: Request, requested_base: Optional[str] = None) -> str:
    return (
        (requested_base or "").rstrip("/")
        or os.getenv("PUBLIC_API_BASE_URL", "").rstrip("/")
        or str(http_request.base_url).rstrip("/")
    )


def _workflow_leads_for_drafting(workflow: Dict) -> List[Dict]:
    leads = []
    for lead in workflow.get("leads", []):
        if not lead.get("email"):
            continue
        leads.append({
            "name": lead.get("name"),
            "title": lead.get("title"),
            "company": lead.get("company"),
            "email": lead.get("email"),
            "linkedin_url": lead.get("linkedin_url"),
            "company_id": lead.get("company_id"),
            "company_profile": lead.get("company_profile") or {},
            "company_intelligence": lead.get("company_intelligence") or {},
            "score": lead.get("revenue_score"),
            "revenue_score": lead.get("revenue_score"),
            "revenue_tier": lead.get("revenue_tier"),
            "buying_stage": lead.get("buying_stage"),
            "next_best_action": lead.get("next_best_action"),
            "signals_found": lead.get("revenue_signals", []),
        })
    return leads


@app.post("/api/autonomous-workflows/start")
async def start_autonomous_workflow(
    payload: AutonomousWorkflowStartRequest,
    http_request: Request,
    current_user: Dict = Depends(get_current_user)
):
    """Create the end-to-end autonomous workflow from a completed pipeline job."""
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM pipeline_jobs WHERE id = ? AND user_id = ?",
            (payload.job_id, current_user['id'])
        )
        job = cursor.fetchone()
        conn.close()

        if not job:
            raise HTTPException(status_code=404, detail="Pipeline job not found")
        if job['status'] != 'completed':
            raise HTTPException(status_code=400, detail=f"Job is not completed (status: {job['status']})")

        job_config = _parse_job_config(job)
        results = _ensure_revenue_intelligence(_parse_job_results(job), job_config, job_id=job["id"])
        public_base_url = _workflow_public_base(http_request, payload.public_base_url)
        workflow = autonomous_workflow.create_workflow_run(
            user_id=current_user['id'],
            job_id=payload.job_id,
            pipeline_type=job['pipeline_type'],
            results=results,
            job_config=job_config,
            options={
                "generate_email": payload.generate_email,
                "require_approval": payload.require_approval,
                "auto_send_email": payload.auto_send_email,
                "enable_voice_assistant": payload.enable_voice_assistant,
                "voice_provider": payload.voice_provider,
                "voice_min_revenue_score": payload.voice_min_revenue_score,
                "tracking_enabled": True,
                "public_base_url": public_base_url,
            },
        )

        if payload.generate_email:
            if not EMAIL_DRAFTS_AVAILABLE:
                workflow["status"] = "email_generation_unavailable"
                workflow["email_error"] = "Email drafts module not available"
            else:
                leads_for_drafts = _workflow_leads_for_drafting(workflow)
                if leads_for_drafts:
                    try:
                        pipeline_source = (
                            "pipeline1" if "pipeline1" in str(job['pipeline_type']).lower()
                            else "pipeline2" if "pipeline2" in str(job['pipeline_type']).lower()
                            else "pipeline3" if "pipeline3" in str(job['pipeline_type']).lower()
                            else str(job['pipeline_type'] or "unknown")
                        )
                        sender_profile = _sender_profile_for_user(current_user)
                        draft_result = draft_emails(
                            leads=leads_for_drafts,
                            icp_topic=payload.icp_topic or job_config.get("topic", ""),
                            job_id=workflow["id"],
                            pipeline_source=pipeline_source,
                            sender_name=sender_profile["sender_name"],
                            sender_company=sender_profile["sender_company"],
                            sender_value_prop=sender_profile.get("value_proposition", ""),
                            booking_link=sender_profile.get("booking_link", ""),
                        )
                        _register_draft_batch(
                            file_id=workflow["id"],
                            user_id=current_user["id"],
                            icp_topic=payload.icp_topic or job_config.get("topic", ""),
                            pipeline_source=pipeline_source,
                        )
                        drafts = load_drafts(workflow["id"])
                        workflow = autonomous_workflow.attach_drafts_to_workflow(
                            workflow,
                            drafts=drafts,
                            draft_result=draft_result,
                            public_base_url=public_base_url,
                        )

                        if payload.auto_send_email and not payload.require_approval:
                            def _wf_sender(to_email: str, subject: str, body: str, lead_metadata: Dict = None):
                                return _dispatch_cadence_email(
                                    to_email=to_email,
                                    subject=subject,
                                    body=body,
                                    user_id=current_user["id"],
                                    allow_simulation=False,
                                )

                            send_result = send_all_drafts(workflow["id"], delay=1.0, custom_sender_func=_wf_sender)
                            drafts = load_drafts(workflow["id"])
                            workflow = autonomous_workflow.apply_send_result(workflow, send_result, drafts=drafts)
                    except Exception as draft_error:
                        workflow["status"] = "email_generation_failed"
                        workflow["email_error"] = str(draft_error)
                        autonomous_workflow.refresh_workflow_summary(workflow)
                else:
                    workflow["status"] = "no_email_leads"
                    workflow["email_draft_result"] = {
                        "total": 0,
                        "drafted": 0,
                        "skipped_no_email": len(workflow.get("leads", [])),
                    }
                    autonomous_workflow.refresh_workflow_summary(workflow)

        workflow = autonomous_workflow.save_workflow(workflow)
        return {
            "message": "Autonomous workflow created",
            "workflow": workflow,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Start autonomous workflow error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/autonomous-workflows")
async def list_autonomous_workflows(
    current_user: Dict = Depends(get_current_user),
    limit: int = 20
):
    try:
        workflows = autonomous_workflow.list_workflows(current_user['id'], limit=limit)
        return {"workflows": workflows, "total": len(workflows)}
    except Exception as e:
        logger.error(f"List autonomous workflows error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/autonomous-workflows/{workflow_id}")
async def get_autonomous_workflow(
    workflow_id: str,
    current_user: Dict = Depends(get_current_user)
):
    try:
        workflow = autonomous_workflow.get_workflow(workflow_id, user_id=current_user['id'])
        if not workflow:
            raise HTTPException(status_code=404, detail="Workflow not found")
        return {"workflow": workflow}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Get autonomous workflow error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/autonomous-workflows/{workflow_id}/events")
async def record_autonomous_workflow_event(
    workflow_id: str,
    payload: AutonomousWorkflowEventRequest,
    current_user: Dict = Depends(get_current_user)
):
    try:
        metadata = payload.metadata or {}
        if payload.subject is not None:
            metadata["subject"] = payload.subject
        if payload.body is not None:
            metadata["body"] = payload.body
        workflow = autonomous_workflow.record_event(
            workflow_id,
            user_id=current_user['id'],
            lead_key=payload.lead_key,
            event_type=payload.event_type,
            metadata=metadata,
        )
        return {"message": "Workflow event recorded", "workflow": workflow}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Record autonomous workflow event error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/replies/classify")
async def classify_reply_endpoint(
    payload: ReplyClassificationRequest,
    current_user: Dict = Depends(get_current_user)
):
    try:
        classification = autonomous_workflow.classify_reply(payload.body, payload.subject or "")
        workflow = None
        if payload.workflow_id and payload.lead_key:
            workflow = autonomous_workflow.record_event(
                payload.workflow_id,
                user_id=current_user['id'],
                lead_key=payload.lead_key,
                event_type="reply",
                metadata={
                    "subject": payload.subject or "",
                    "body": payload.body,
                    "classification": classification,
                },
            )
        return {
            "classification": classification,
            "workflow": workflow,
        }
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Classify reply error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/voice-assistant/recommended-flow")
async def get_voice_assistant_recommended_flow(current_user: Dict = Depends(get_current_user)):
    return autonomous_workflow.recommended_voice_flow()


@app.post("/api/autonomous-workflows/{workflow_id}/voice/queue")
async def queue_voice_assistant_candidates(
    workflow_id: str,
    payload: VoiceQueueRequest,
    current_user: Dict = Depends(get_current_user)
):
    try:
        workflow = autonomous_workflow.queue_voice_candidates(
            workflow_id,
            user_id=current_user['id'],
            enable_voice=payload.enable_voice,
            voice_min_revenue_score=payload.voice_min_revenue_score,
            voice_provider=payload.voice_provider,
        )
        return {
            "message": "Voice assistant settings updated",
            "workflow": workflow,
            "voice_flow": autonomous_workflow.recommended_voice_flow(),
        }
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Queue voice candidates error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/autonomous-workflows/{workflow_id}/meeting/book")
async def record_meeting_booking(
    workflow_id: str,
    payload: MeetingBookingRequest,
    current_user: Dict = Depends(get_current_user)
):
    try:
        workflow = autonomous_workflow.record_event(
            workflow_id,
            user_id=current_user['id'],
            lead_key=payload.lead_key,
            event_type="meeting_booked",
            metadata={
                "meeting_time": payload.meeting_time,
                "meeting_url": payload.meeting_url,
                "notes": payload.notes,
            },
        )
        return {"message": "Meeting booking recorded", "workflow": workflow}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Record meeting booking error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/autonomous-workflows/{workflow_id}/crm/sync")
async def record_crm_sync(
    workflow_id: str,
    payload: CRMSyncRequest,
    current_user: Dict = Depends(get_current_user)
):
    try:
        workflow = autonomous_workflow.record_event(
            workflow_id,
            user_id=current_user['id'],
            lead_key=payload.lead_key,
            event_type="crm_synced",
            metadata={
                "crm_name": payload.crm_name,
                "crm_record_url": payload.crm_record_url,
                "status": payload.status,
                "notes": payload.notes,
            },
        )
        return {"message": "CRM sync recorded", "workflow": workflow}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Record CRM sync error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


TRANSPARENT_GIF = bytes.fromhex(
    "47494638396101000100800000ffffff00000021f90401000000002c00000000010001000002024401003b"
)


@app.get("/api/outreach/track/open/{tracking_id}.gif")
async def track_email_open(tracking_id: str):
    try:
        autonomous_workflow.record_tracking_event(tracking_id, "open", {"source": "tracking_pixel"})
    except Exception as e:
        logger.warning(f"Open tracking failed: {e}")
    return Response(
        content=TRANSPARENT_GIF,
        media_type="image/gif",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"}
    )


@app.get("/api/outreach/track/click/{tracking_id}")
async def track_email_click(tracking_id: str, url: Optional[str] = None):
    try:
        autonomous_workflow.record_tracking_event(tracking_id, "click", {"source": "tracked_link", "url": url})
    except Exception as e:
        logger.warning(f"Click tracking failed: {e}")
    if url and re.match(r"^https?://", url):
        return RedirectResponse(url=url)
    return {"tracked": True}


# ==================== EMAIL DRAFT ENDPOINTS ====================

# Import email_outreach draft management functions
try:
    raise ImportError("Email draft module is loaded lazily")
    from backend.app.pipeline3.email_outreach import (
        list_draft_files,
        load_drafts,
        update_draft,
        send_draft,
        send_all_drafts,
        draft_emails,
    )
    EMAIL_DRAFTS_AVAILABLE = True
except ImportError as _e:
    EMAIL_DRAFTS_AVAILABLE = False
    logger.warning(f"⚠️ Email draft module not available: {_e}")


EMAIL_DRAFTS_AVAILABLE = True
_EMAIL_DRAFT_FUNCS = None


def _load_email_draft_funcs():
    global _EMAIL_DRAFT_FUNCS
    if _EMAIL_DRAFT_FUNCS is None:
        try:
            from backend.app.pipeline3.email_outreach import (
                list_draft_files as _list_draft_files,
                load_drafts as _load_drafts,
                update_draft as _update_draft,
                send_draft as _send_draft,
                send_all_drafts as _send_all_drafts,
                draft_emails as _draft_emails,
            )
        except Exception as exc:
            logger.warning(f"Email draft module not available: {exc}")
            raise HTTPException(status_code=501, detail=f"Email drafts module not available: {exc}")

        _EMAIL_DRAFT_FUNCS = {
            "list_draft_files": _list_draft_files,
            "load_drafts": _load_drafts,
            "update_draft": _update_draft,
            "send_draft": _send_draft,
            "send_all_drafts": _send_all_drafts,
            "draft_emails": _draft_emails,
        }
    return _EMAIL_DRAFT_FUNCS


def list_draft_files(*args, **kwargs):
    return _load_email_draft_funcs()["list_draft_files"](*args, **kwargs)


def load_drafts(*args, **kwargs):
    return _load_email_draft_funcs()["load_drafts"](*args, **kwargs)


def update_draft(*args, **kwargs):
    return _load_email_draft_funcs()["update_draft"](*args, **kwargs)


def send_draft(*args, **kwargs):
    return _load_email_draft_funcs()["send_draft"](*args, **kwargs)


def send_all_drafts(*args, **kwargs):
    return _load_email_draft_funcs()["send_all_drafts"](*args, **kwargs)


def draft_emails(*args, **kwargs):
    return _load_email_draft_funcs()["draft_emails"](*args, **kwargs)


class DraftUpdateRequest(BaseModel):
    subject: Optional[str] = None
    body: Optional[str] = None


class GenerateDraftsRequest(BaseModel):
    job_id: str = Field(..., description="Pipeline job ID whose results to draft emails for")
    icp_topic: str = Field("", description="ICP topic for email personalisation")


def _register_draft_batch(file_id: str, user_id: int, icp_topic: str = "", pipeline_source: str = "") -> None:
    """Record user ownership of a draft batch in SQLite for multi-tenant isolation."""
    if not file_id:
        return
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT OR REPLACE INTO draft_batches (file_id, user_id, icp_topic, pipeline_source, created_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            """,
            (file_id, user_id, icp_topic or "", pipeline_source or ""),
        )
        conn.commit()
        conn.close()
    except Exception as exc:
        logger.warning(f"Could not register draft batch ownership: {exc}")


def _user_owns_draft_batch(file_id: str, user_id: int) -> bool:
    """Verify the requesting customer owns the draft batch (or legacy owner mode is active)."""
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        cursor = conn.cursor()
        cursor.execute("SELECT user_id FROM draft_batches WHERE file_id = ?", (file_id,))
        row = cursor.fetchone()
        if row is not None:
            conn.close()
            return int(row[0]) == int(user_id)
        # Fallback: check if file_id matches a pipeline_job owned by this user
        cursor.execute("SELECT user_id FROM pipeline_jobs WHERE id = ?", (file_id,))
        job_row = cursor.fetchone()
        conn.close()
        if job_row is not None:
            return int(job_row[0]) == int(user_id)
    except Exception as exc:
        logger.warning(f"Draft ownership check warning: {exc}")
    return INCLUDE_LEGACY_GLOBAL_LEADS


@app.get("/api/email-drafts")
async def get_draft_batches(current_user: Dict = Depends(get_current_user)):
    """List draft batch files belonging to the current customer (newest first)."""
    if not EMAIL_DRAFTS_AVAILABLE:
        raise HTTPException(status_code=501, detail="Email drafts module not available")
    try:
        all_files = set(list_draft_files())
        conn = sqlite3.connect(USERS_DB_PATH)
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT file_id FROM draft_batches WHERE user_id = ?
            UNION
            SELECT id AS file_id FROM pipeline_jobs WHERE user_id = ?
            """,
            (current_user["id"], current_user["id"]),
        )
        owned_ids = {row[0] for row in cursor.fetchall()}
        conn.close()

        # Also include autonomous workflow IDs owned by user
        try:
            wf_ids = {w.get("id") for w in autonomous_workflow.list_workflows(current_user["id"], limit=50) if w.get("id")}
            owned_ids.update(wf_ids)
        except Exception:
            pass

        if INCLUDE_LEGACY_GLOBAL_LEADS:
            batches = list_draft_files()
        else:
            ordered = [f for f in list_draft_files() if f in owned_ids and f in all_files]
            batches = ordered
        return {"batches": batches}
    except Exception as e:
        logger.error(f"List draft files error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/email-drafts/generate")
async def generate_email_drafts(
    request: GenerateDraftsRequest,
    background_tasks: BackgroundTasks,
    current_user: Dict = Depends(get_current_user)
):
    """
    Generate email drafts for leads from ANY pipeline's results.
    Loads the pipeline results by job_id, extracts leads, and calls draft_emails().
    Works for Pipeline 1, 2, and 3.
    """
    if not EMAIL_DRAFTS_AVAILABLE:
        raise HTTPException(status_code=501, detail="Email drafts module not available")

    try:
        job_id = request.job_id

        # Load pipeline results from jobs table
        conn = sqlite3.connect(USERS_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            "SELECT status, results FROM pipeline_jobs WHERE id = ? AND user_id = ?",
            (job_id, current_user['id'])
        )
        row = cursor.fetchone()
        conn.close()

        if not row:
            raise HTTPException(status_code=404, detail="Pipeline job not found")
        if row['status'] != 'completed':
            raise HTTPException(status_code=400, detail=f"Job is not completed (status: {row['status']})")

        results = json.loads(row['results']) if isinstance(row['results'], str) else row['results']
        if not results:
            raise HTTPException(status_code=400, detail="No results found for this job")

        # Detect pipeline type and extract leads
        pipeline_type = results.get('pipeline', '')
        leads = results.get('leads', [])

        if not leads:
            raise HTTPException(status_code=400, detail="No leads found in results")

        # Filter to leads with email
        leads_with_email = [
            l for l in leads
            if l.get('email') and l['email'] != 'N/A'
        ]

        if not leads_with_email:
            raise HTTPException(status_code=400, detail="No leads with email addresses found")

        # Determine pipeline_source from pipeline type
        if 'pipeline1' in pipeline_type:
            pipeline_source = 'pipeline1'
        elif 'pipeline2' in pipeline_type:
            pipeline_source = 'pipeline2'
        elif 'pipeline3' in pipeline_type:
            pipeline_source = 'pipeline3'
        else:
            pipeline_source = pipeline_type or 'unknown'

        # Generate drafts (synchronous — runs in request)
        sender_profile = _sender_profile_for_user(current_user)
        draft_result = draft_emails(
            leads=leads_with_email,
            icp_topic=request.icp_topic,
            job_id=job_id,
            pipeline_source=pipeline_source,
            sender_name=sender_profile["sender_name"],
            sender_company=sender_profile["sender_company"],
            sender_value_prop=sender_profile.get("value_proposition", ""),
            booking_link=sender_profile.get("booking_link", ""),
        )
        _register_draft_batch(
            file_id=job_id,
            user_id=current_user["id"],
            icp_topic=request.icp_topic,
            pipeline_source=pipeline_source,
        )

        return {
            "message": f"Generated {draft_result['drafted']} email drafts",
            "job_id": job_id,
            "pipeline_source": pipeline_source,
            **draft_result
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Generate drafts error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/email-drafts/{file_id}")
async def get_drafts(file_id: str, current_user: Dict = Depends(get_current_user)):
    """Get all drafts in a batch file."""
    if not EMAIL_DRAFTS_AVAILABLE:
        raise HTTPException(status_code=501, detail="Email drafts module not available")
    if not _user_owns_draft_batch(file_id, current_user["id"]):
        raise HTTPException(status_code=404, detail="Draft batch not found")
    try:
        drafts = load_drafts(file_id)
        if not drafts:
            raise HTTPException(status_code=404, detail="Draft batch not found")
        return {"file_id": file_id, "drafts": drafts, "total": len(drafts)}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Load drafts error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.put("/api/email-drafts/{file_id}/{draft_id}")
async def edit_draft(
    file_id: str,
    draft_id: str,
    request: DraftUpdateRequest,
    current_user: Dict = Depends(get_current_user)
):
    """Update subject and/or body of a single draft."""
    if not EMAIL_DRAFTS_AVAILABLE:
        raise HTTPException(status_code=501, detail="Email drafts module not available")
    if not _user_owns_draft_batch(file_id, current_user["id"]):
        raise HTTPException(status_code=404, detail="Draft batch not found")
    try:
        result = update_draft(file_id, draft_id, request.subject, request.body)
        if "error" in result:
            raise HTTPException(status_code=404, detail=result["error"])
        return {"message": "Draft updated", "draft": result}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Update draft error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/email-drafts/{file_id}/{draft_id}/send")
async def send_single_draft(
    file_id: str,
    draft_id: str,
    current_user: Dict = Depends(get_current_user)
):
    """Send a single draft email using the customer's configured email provider."""
    if not EMAIL_DRAFTS_AVAILABLE:
        raise HTTPException(status_code=501, detail="Email drafts module not available")
    if not _user_owns_draft_batch(file_id, current_user["id"]):
        raise HTTPException(status_code=404, detail="Draft batch not found")
    try:
        def _user_sender(to_email: str, subject: str, body: str, lead_metadata: Dict = None):
            return _dispatch_cadence_email(
                to_email=to_email,
                subject=subject,
                body=body,
                user_id=current_user["id"],
                allow_simulation=False,
            )

        result = send_draft(file_id, draft_id, custom_sender_func=_user_sender)
        if not result.get("success"):
            raise HTTPException(status_code=400, detail=result.get("error", "Send failed"))
        try:
            autonomous_workflow.record_draft_event(
                file_id,
                user_id=current_user['id'],
                draft_id=draft_id,
                event_type="email_sent",
                metadata={"sent_at": datetime.utcnow().isoformat(), "source": "email_drafts_page"},
            )
        except Exception:
            pass
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Send draft error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/email-drafts/{file_id}/send-all")
async def send_all_drafts_endpoint(
    file_id: str,
    current_user: Dict = Depends(get_current_user)
):
    """Send ALL unsent drafts in a batch using the customer's configured email provider."""
    if not EMAIL_DRAFTS_AVAILABLE:
        raise HTTPException(status_code=501, detail="Email drafts module not available")
    if not _user_owns_draft_batch(file_id, current_user["id"]):
        raise HTTPException(status_code=404, detail="Draft batch not found")
    try:
        def _user_sender(to_email: str, subject: str, body: str, lead_metadata: Dict = None):
            return _dispatch_cadence_email(
                to_email=to_email,
                subject=subject,
                body=body,
                user_id=current_user["id"],
                allow_simulation=False,
            )

        result = send_all_drafts(file_id, delay=1.0, custom_sender_func=_user_sender)
        try:
            autonomous_workflow.sync_draft_statuses(
                file_id,
                load_drafts(file_id),
                user_id=current_user['id'],
            )
        except Exception:
            pass
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Send all drafts error: {e}")
        raise HTTPException(status_code=500, detail=str(e))




# ==================== HYBRID ICP SYNTHESIS ENDPOINTS ====================

class HybridSynthesizeRequest(BaseModel):
    capability_brief: str = Field(..., description="What skills, solutions, or products you offer")
    engagement_model: str = Field("custom_engineering", description="Commercial engagement model")
    website_url: Optional[str] = Field("", description="Optional company or portfolio website URL")
    target_locations: Optional[str] = Field("", description="Optional target geographic locations")
    additional_notes: Optional[str] = Field("", description="Optional additional instructions")


@app.post("/api/icp/hybrid-synthesize")
async def hybrid_synthesize_icp(
    request: HybridSynthesizeRequest,
    current_user: Dict = Depends(get_current_user)
):
    """
    Synthesize high-converting ICP configuration and multi-channel pitch strategy.
    Combines passive website/tech-stack context with active capability brief and engagement model.
    """
    from backend.app.core.hybrid_icp_engine import synthesize_hybrid_icp
    try:
        result = synthesize_hybrid_icp(
            capability_brief=request.capability_brief,
            engagement_model=request.engagement_model,
            website_url=request.website_url,
            target_locations=request.target_locations,
            additional_notes=request.additional_notes
        )
        return result
    except Exception as e:
        logger.error(f"Hybrid ICP synthesis error: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to synthesize ICP: {str(e)}")


# ==================== CADENCE & SALES AUTOMATION ENDPOINTS ====================

from backend.app.core import cadence_engine
cadence_engine.init_cadence_db()


class CadenceDraftRequest(BaseModel):
    lead: Dict[str, Any]
    pitch_type: Optional[str] = "auto"
    custom_instructions: Optional[str] = ""
    engagement_model: Optional[str] = None


class CadenceSendAndEnrollRequest(BaseModel):
    lead: Dict[str, Any]
    subject: str
    body: str
    enable_followup: bool = True
    enable_voice: bool = True
    followup_delay_hours: int = 36


class CadenceConversionRequest(BaseModel):
    email: str
    outcome: str = "meeting_booked"
    meeting_time: Optional[str] = ""
    notes: Optional[str] = ""


def _dispatch_cadence_email(
    to_email: str,
    subject: str,
    body: str,
    user_id: int,
    allow_simulation: bool = True,
    bypass_quota: bool = False,
) -> Dict[str, Any]:
    """Dispatch email via the customer's configured email provider (Gmail, SMTP, SendGrid, or Company Domain)."""
    suppressed, sup_reason = app_governance.is_email_suppressed(to_email, user_id=user_id)
    if suppressed:
        app_governance.log_governance_event(
            user_id=user_id,
            action="email_blocked_suppressed",
            resource_type="email",
            resource_id=to_email,
            outcome="blocked",
            details={"reason": sup_reason},
        )
        return {
            "success": False,
            "provider": "suppression_guard",
            "status": "suppressed",
            "error": f"Recipient is on the Do-Not-Contact suppression list ({sup_reason})",
        }

    if not bypass_quota:
        try:
            app_governance.check_send_quota_or_raise(user_id, count=1)
        except PermissionError as quota_err:
            app_governance.log_governance_event(
                user_id=user_id,
                action="email_blocked_quota",
                resource_type="email",
                resource_id=to_email,
                outcome="blocked",
                details={"error": str(quota_err)},
            )
            return {
                "success": False,
                "provider": "quota_guard",
                "status": "quota_exceeded",
                "error": str(quota_err),
            }

    safe_subject = re.sub(r"[\r\n]+", " ", str(subject or "")).strip()[:200]
    configured_error = None
    try:
        conn = sqlite3.connect(USERS_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM email_settings WHERE user_id = ?", (user_id,))
        settings_row = cursor.fetchone()
        conn.close()

        if settings_row:
            email_mode = (settings_row["email_mode"] or "personal").lower()
            provider = (settings_row["provider"] or "").lower()
            from_email = (settings_row["from_email"] or "").strip()
            from_name = (settings_row["from_name"] or "Sales Team").strip()
            cfg = _decrypt_email_config(settings_row["config"])
            unsubscribe_hdr = f"<mailto:{from_email}?subject=unsubscribe>" if from_email else ""

            if email_mode == "company_domain":
                key = os.getenv("COMPANY_SENDGRID_API_KEY")
                if key and key != "your_sendgrid_api_key_here":
                    import requests
                    r = requests.post(
                        "https://api.sendgrid.com/v3/mail/send",
                        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                        json={
                            "personalizations": [{"to": [{"email": to_email}]}],
                            "from": {"email": from_email, "name": from_name},
                            "subject": safe_subject,
                            "headers": {"List-Unsubscribe": unsubscribe_hdr} if unsubscribe_hdr else {},
                            "content": [{"type": "text/plain", "value": body}],
                        },
                        timeout=15,
                    )
                    if r.status_code in [200, 202]:
                        app_governance.record_api_usage(user_id=user_id, endpoint="email_send", cost=0.0)
                        try:
                            subscription_manager.track_email_usage(user_id, 1)
                        except Exception:
                            pass
                        return {"success": True, "provider": "company_sendgrid", "status": "sent", "simulated": False}
                    configured_error = f"SendGrid HTTP {r.status_code}: {r.text[:200]}"
                else:
                    configured_error = "Company SendGrid API key is not configured on this server. Please switch to Personal Email (Gmail/SMTP/SendGrid)."

            elif provider == "sendgrid" and cfg.get("sendgrid_api_key"):
                import requests
                r = requests.post(
                    "https://api.sendgrid.com/v3/mail/send",
                    headers={"Authorization": f"Bearer {cfg['sendgrid_api_key']}", "Content-Type": "application/json"},
                    json={
                        "personalizations": [{"to": [{"email": to_email}]}],
                        "from": {"email": from_email, "name": from_name},
                        "subject": safe_subject,
                        "headers": {"List-Unsubscribe": unsubscribe_hdr} if unsubscribe_hdr else {},
                        "content": [{"type": "text/plain", "value": body}],
                    },
                    timeout=15,
                )
                if r.status_code in [200, 202]:
                    app_governance.record_api_usage(user_id=user_id, endpoint="email_send", cost=0.0)
                    try:
                        subscription_manager.track_email_usage(user_id, 1)
                    except Exception:
                        pass
                    return {"success": True, "provider": "sendgrid", "status": "sent", "simulated": False}
                configured_error = f"SendGrid HTTP {r.status_code}: {r.text[:200]}"

            elif provider == "gmail" and cfg.get("gmail_app_password") and from_email:
                import smtplib
                from email.mime.text import MIMEText
                msg = MIMEText(body, "plain", "utf-8")
                msg["Subject"] = safe_subject
                msg["From"] = f"{from_name} <{from_email}>" if from_name else from_email
                msg["To"] = to_email
                if unsubscribe_hdr:
                    msg["List-Unsubscribe"] = unsubscribe_hdr
                with smtplib.SMTP("smtp.gmail.com", 587, timeout=20) as server:
                    server.starttls()
                    server.login(from_email, cfg["gmail_app_password"])
                    server.send_message(msg)
                app_governance.record_api_usage(user_id=user_id, endpoint="email_send", cost=0.0)
                try:
                    subscription_manager.track_email_usage(user_id, 1)
                except Exception:
                    pass
                return {"success": True, "provider": "gmail_smtp", "status": "sent", "simulated": False}

            elif (provider == "smtp" or email_mode == "custom_smtp") and cfg.get("smtp_host"):
                import smtplib
                from email.mime.text import MIMEText
                smtp_port = int(cfg.get("smtp_port") or 587)
                smtp_user = (cfg.get("smtp_username") or from_email or "").strip()
                smtp_pass = cfg.get("smtp_password") or ""
                msg = MIMEText(body, "plain", "utf-8")
                msg["Subject"] = safe_subject
                msg["From"] = f"{from_name} <{from_email or smtp_user}>"
                msg["To"] = to_email
                if unsubscribe_hdr:
                    msg["List-Unsubscribe"] = unsubscribe_hdr
                if smtp_port == 465:
                    with smtplib.SMTP_SSL(cfg["smtp_host"], smtp_port, timeout=20) as server:
                        if smtp_user and smtp_pass:
                            server.login(smtp_user, smtp_pass)
                        server.send_message(msg)
                else:
                    with smtplib.SMTP(cfg["smtp_host"], smtp_port, timeout=20) as server:
                        server.starttls()
                        if smtp_user and smtp_pass:
                            server.login(smtp_user, smtp_pass)
                        server.send_message(msg)
                app_governance.record_api_usage(user_id=user_id, endpoint="email_send", cost=0.0)
                try:
                    subscription_manager.track_email_usage(user_id, 1)
                except Exception:
                    pass
                return {"success": True, "provider": "custom_smtp", "status": "sent", "simulated": False}
            else:
                configured_error = "Email provider selected but credentials are incomplete. Please update Settings > Email."
        else:
            configured_error = "No email provider configured yet. Please configure Gmail, Custom SMTP, or SendGrid in Settings."
    except Exception as exc:
        configured_error = str(exc)
        logger.warning(f"Cadence email direct send failed for user {user_id}: {exc}")

    if not allow_simulation:
        return {"success": False, "provider": "unconfigured", "status": "failed", "error": configured_error or "Email provider not configured"}

    logger.info(f"Cadence email simulated (no live email credentials) for {to_email}: {safe_subject}")
    return {
        "success": True,
        "provider": "simulated_local",
        "status": "simulated",
        "simulated": True,
        "to": to_email,
        "warning": configured_error or "Simulated delivery (configure Gmail/SMTP/SendGrid in Settings for live sending).",
    }


@app.post("/api/settings/email/test")
async def test_email_connection(
    request: Optional[EmailTestRequest] = None,
    current_user: Dict = Depends(get_current_user),
):
    """Send a test email using the logged-in customer's saved email settings."""
    target_email = (request.to_email if request and request.to_email else current_user["email"]).strip()
    sender_profile = _sender_profile_for_user(current_user)
    res = _dispatch_cadence_email(
        to_email=target_email,
        subject="Test Email Connection — Lead Generation Platform",
        body=(
            f"Hello {sender_profile['sender_name']},\n\n"
            f"Your outbound email settings are connected and ready for live prospecting!\n\n"
            f"Company: {sender_profile['sender_company'] or 'Your Workspace'}\n"
        ),
        user_id=current_user["id"],
        allow_simulation=False,
        bypass_quota=True,
    )
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error") or "Email test failed")
    return {
        "status": "success",
        "message": f"Test email sent to {target_email} via {res.get('provider')}",
        "provider": res.get("provider"),
    }


@app.post("/api/cadence/draft-single")
async def generate_single_lead_draft(
    request: CadenceDraftRequest,
    current_user: Dict = Depends(get_current_user)
):
    """Generate role-aligned draft for an individual lead."""
    sender_profile = _sender_profile_for_user(current_user)
    draft = cadence_engine.generate_personalized_draft(
        lead=request.lead,
        pitch_type=request.pitch_type or "auto",
        custom_instructions=request.custom_instructions or "",
        sender_name=sender_profile["sender_name"],
        sender_company=sender_profile["sender_company"],
        engagement_model=(
            request.engagement_model
            or request.lead.get("engagement_model")
            or sender_profile.get("engagement_model")
        ),
    )
    if sender_profile.get("booking_link") and sender_profile["booking_link"] not in (draft.get("body") or ""):
        body_text = draft.get("body") or ""
        if "Best regards," in body_text:
            draft["body"] = body_text.replace(
                "Best regards,",
                f"Feel free to grab a convenient slot directly: {sender_profile['booking_link']}\n\nBest regards,",
                1,
            )
    return {"status": "success", "draft": draft}


@app.post("/api/cadence/send-and-enroll")
async def send_lead_and_enroll_cadence(
    request: CadenceSendAndEnrollRequest,
    current_user: Dict = Depends(get_current_user)
):
    """Send personalized email and enroll prospect in 24-48h automated follow-up + voice cadence."""
    to_email = (request.lead.get("email") or "").strip()
    if not to_email:
        raise HTTPException(status_code=400, detail="Lead has no valid email address")

    send_res = _dispatch_cadence_email(
        to_email=to_email,
        subject=request.subject,
        body=request.body,
        user_id=current_user["id"]
    )
    if not send_res.get("success"):
        status_tag = send_res.get("status")
        if status_tag == "suppressed":
            raise HTTPException(status_code=403, detail=send_res.get("error") or "Recipient suppressed")
        if status_tag == "quota_exceeded":
            raise HTTPException(status_code=429, detail=send_res.get("error") or "Sending quota reached")
        raise HTTPException(status_code=400, detail=send_res.get("error") or "Email dispatch failed")
    
    enrollment = cadence_engine.enroll_lead_in_cadence(
        user_id=current_user["id"],
        lead=request.lead,
        subject=request.subject,
        body=request.body,
        enable_followup=request.enable_followup,
        enable_voice=request.enable_voice,
        followup_delay_hours=request.followup_delay_hours,
    )
    
    return {
        "status": "success",
        "message": f"Email dispatched to {to_email} and enrolled in automated cadence.",
        "send_details": send_res,
        "cadence": enrollment,
    }


@app.post("/api/cadence/process-followups")
async def process_cadence_followups(
    current_user: Dict = Depends(get_current_user)
):
    """
    Automated Follow-up & Voice Escalation:
    1. Sends follow-up emails for any lead sent 24-48h ago with zero reply.
    2. Escalates to AI Voice Agent for leads with no reply after follow-up.
    """
    def _sender_wrapper(to_email, subject, body, user_id):
        return _dispatch_cadence_email(to_email, subject, body, user_id)
        
    result = cadence_engine.process_automated_cadence(
        user_id=current_user["id"],
        send_email_func=_sender_wrapper
    )
    return result


@app.get("/api/cadence/leads")
async def get_cadence_leads(
    temperature: Optional[str] = None,
    step: Optional[int] = None,
    current_user: Dict = Depends(get_current_user)
):
    """Retrieve all leads active in sales cadences."""
    leads = cadence_engine.list_cadence_leads(
        user_id=current_user["id"],
        temperature=temperature,
        step=step,
    )
    return {"leads": leads, "total": len(leads)}


@app.post("/api/cadence/record-conversion")
async def record_cadence_conversion(
    request: CadenceConversionRequest,
    current_user: Dict = Depends(get_current_user)
):
    """Halt cadence immediately and mark lead as converted/meeting booked."""
    res = cadence_engine.record_lead_conversion(
        lead_email=request.email,
        outcome=request.outcome,
        meeting_time=request.meeting_time or "",
        notes=request.notes or "",
        user_id=current_user["id"],
    )
    return res


# ==================== GOVERNANCE, SUPPRESSION & OBSERVABILITY ENDPOINTS ====================

class SuppressionRequest(BaseModel):
    email: EmailStr
    reason: Optional[str] = "manual_dnc"


@app.get("/api/governance/suppressions")
async def get_suppressions(
    limit: int = 100,
    current_user: Dict = Depends(get_current_user),
):
    """List Do-Not-Contact / unsubscribed emails active for this customer."""
    items = app_governance.list_suppressions(current_user["id"], limit=limit)
    return {"status": "success", "suppressions": items, "total": len(items)}


@app.post("/api/governance/suppressions")
async def create_suppression(
    request: SuppressionRequest,
    current_user: Dict = Depends(get_current_user),
):
    """Add an email address to the customer's Do-Not-Contact suppression list."""
    entry = app_governance.add_suppression(
        email=str(request.email),
        user_id=current_user["id"],
        reason=(request.reason or "manual_dnc").strip(),
        source="manual_ui",
    )
    return {"status": "success", "suppression": entry}


@app.delete("/api/governance/suppressions")
async def delete_suppression(
    email: str,
    current_user: Dict = Depends(get_current_user),
):
    """Remove a tenant-level Do-Not-Contact suppression entry."""
    deleted = app_governance.remove_suppression(email=email, user_id=current_user["id"])
    if not deleted:
        raise HTTPException(status_code=404, detail="Suppression entry not found for your account")
    return {"status": "success", "removed": email}


@app.get("/api/observability/summary")
async def get_observability_summary(current_user: Dict = Depends(get_current_user)):
    """Return customer-scoped quota usage, agentic verification defect metrics, and audit log events."""
    return app_governance.get_user_observability_summary(current_user["id"])


@app.get("/api/observability/system")
async def get_system_observability(admin_user: Dict = Depends(require_admin)):
    """[Admin] System readiness, storage headroom, and platform-wide database metrics."""
    readiness = app_governance.system_readiness_snapshot(USERS_DB_PATH)
    conn = sqlite3.connect(USERS_DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM users")
    users_count = int(cursor.fetchone()[0])
    cursor.execute("SELECT status, COUNT(*) FROM pipeline_jobs GROUP BY status")
    jobs_by_status = {row[0]: row[1] for row in cursor.fetchall()}
    cursor.execute("SELECT COUNT(*) FROM suppression_list")
    suppressed_total = int(cursor.fetchone()[0])
    conn.close()
    return {
        "status": "success",
        "readiness": readiness,
        "platform": {
            "total_users": users_count,
            "jobs_by_status": jobs_by_status,
            "total_suppressions": suppressed_total,
        },
    }


# Include subscription router BEFORE mounting StaticFiles("/") catch-all
if subscription_router:
    app.include_router(subscription_router, prefix="/api", tags=["subscription"])
    logger.info("✅ Subscription routes included")

# ==================== SERVE FRONTEND (OPTIONAL - For combined deployment) ====================

# For separate deployment, comment out this entire section
# Frontend should be deployed to Vercel/Netlify/etc.

SERVE_FRONTEND_LOCALLY = os.getenv("SERVE_FRONTEND", "true").lower() == "true"

if SERVE_FRONTEND_LOCALLY:
    frontend_path = Path(__file__).parent.parent / "frontend"
    if frontend_path.exists():
        index_file = frontend_path / "index.html"
        if index_file.exists():
            @app.get("/", include_in_schema=False)
            async def serve_index():
                return FileResponse(str(index_file))
        app.mount("/", StaticFiles(directory=str(frontend_path), html=True), name="frontend")
        logger.info("✅ Unified Fullstack Mode: Frontend mounted at / (serving index.html, styles.css, app.js)")
    else:
        logger.warning("⚠️ SERVE_FRONTEND=true but frontend directory not found")
else:
    logger.info("ℹ️ Running in API-only mode (separate frontend deployment)")

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    logger.info("🚀 Starting Lead Generation Tool - Unified Frontend + Backend")
    logger.info(f"📊 Access the full app at: http://0.0.0.0:{port}")
    uvicorn.run("api.main:app", host="0.0.0.0", port=port, reload=os.getenv("RELOAD", "false").lower() == "true")
