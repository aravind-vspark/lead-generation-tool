"""Company-aware intelligence layer for pipeline results.

This module upgrades lead-centric outputs into company-aware lead records while
keeping the existing discovery, enrichment, scoring, and outreach systems intact.
It is deliberately provider-light by default: it consolidates evidence already
returned by the pipelines, persists canonical company records in SQLite, and
leaves live research hooks opt-in so lead generation is not blocked by another
network dependency.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from copy import deepcopy
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse


from backend.app.core.db_paths import USERS_DB_PATH

DEFAULT_DB_PATH = os.getenv("COMPANY_INTELLIGENCE_DB", USERS_DB_PATH)
COMPANY_INTELLIGENCE_VERSION = "2026.08.14"
COMPANY_PROFILE_FRESHNESS_DAYS = int(os.getenv("COMPANY_PROFILE_FRESHNESS_DAYS", "30"))

TECH_KEYWORDS = {
    "react": ("React", ("react", "next.js", "nextjs")),
    "node": ("Node.js", ("node.js", "nodejs", "express")),
    "python": ("Python", ("python", "django", "flask", "fastapi")),
    "aws": ("AWS", ("aws", "amazon web services", "ec2", "s3")),
    "azure": ("Azure", ("azure", "microsoft cloud")),
    "gcp": ("Google Cloud", ("google cloud", "gcp")),
    "salesforce": ("Salesforce", ("salesforce", "force.com")),
    "hubspot": ("HubSpot", ("hubspot",)),
    "stripe": ("Stripe", ("stripe",)),
    "shopify": ("Shopify", ("shopify",)),
    "kubernetes": ("Kubernetes", ("kubernetes", "k8s")),
    "snowflake": ("Snowflake", ("snowflake",)),
    "databricks": ("Databricks", ("databricks",)),
    "openai": ("OpenAI", ("openai", "gpt", "chatgpt")),
}

CLASSIFICATION_TERMS = {
    "B2B": ("b2b", "enterprise", "business customers", "sales team", "companies", "workforce"),
    "SaaS": ("saas", "software as a service", "subscription", "platform", "cloud software"),
    "Startup": ("startup", "seed", "series a", "series b", "venture", "funding", "raised"),
    "Technology": ("technology", "software", "ai", "data", "platform", "automation", "cloud"),
    "AI": ("ai", "artificial intelligence", "machine learning", "llm", "generative"),
    "Digital": ("digital", "online", "ecommerce", "e-commerce", "cloud", "web"),
    "E-commerce": ("ecommerce", "e-commerce", "shopify", "retail", "online store"),
    "Merchant": ("merchant", "payments", "stripe", "pos", "checkout", "commerce"),
}

SIGNAL_TERMS = {
    "hiring": ("hiring", "careers", "open role", "job", "recruiting", "headcount"),
    "funding": ("funding", "raised", "series a", "series b", "investment", "investor"),
    "expansion": ("expansion", "expanding", "new market", "growth", "new location"),
    "leadership": ("ceo", "cto", "cmo", "cro", "leadership", "appointed", "joins as"),
    "product_launch": ("launch", "launched", "release", "new product", "announces"),
    "partnership": ("partnership", "partner", "partners with", "integration"),
    "engagement": ("comment", "linkedin", "engaged", "post", "recommend", "looking for"),
}


def utc_now() -> str:
    return datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def init_company_intelligence_db(db_path: str = DEFAULT_DB_PATH) -> None:
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS companies (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            primary_domain TEXT,
            description TEXT,
            industry TEXT,
            business_model TEXT,
            employee_count TEXT,
            location TEXT,
            technologies TEXT,
            classifications TEXT,
            confidence REAL DEFAULT 0,
            source_pipeline TEXT,
            first_observed_at TEXT,
            last_observed_at TEXT,
            updated_at TEXT
        )
        """
    )
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_companies_domain ON companies(primary_domain)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_companies_name ON companies(name)")
    _ensure_column(cursor, "companies", "freshness_status", "TEXT DEFAULT 'fresh'")
    _ensure_column(cursor, "companies", "refresh_after", "TEXT")
    _ensure_column(cursor, "companies", "last_refresh_reason", "TEXT")
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS company_domains (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_id TEXT NOT NULL,
            domain TEXT NOT NULL,
            is_primary INTEGER DEFAULT 0,
            source TEXT,
            observed_at TEXT,
            UNIQUE(company_id, domain)
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS company_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_id TEXT NOT NULL,
            attribute TEXT,
            value TEXT,
            source TEXT,
            source_url TEXT,
            observed_at TEXT,
            confidence REAL DEFAULT 0,
            reasoning TEXT
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS company_signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_id TEXT NOT NULL,
            signal_type TEXT NOT NULL,
            description TEXT,
            source TEXT,
            source_url TEXT,
            observed_at TEXT,
            confidence REAL DEFAULT 0,
            metadata TEXT
        )
        """
    )
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_company_signals_company ON company_signals(company_id)")
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS company_industries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_id TEXT NOT NULL,
            industry TEXT NOT NULL,
            confidence REAL DEFAULT 0,
            source TEXT,
            source_url TEXT,
            observed_at TEXT,
            reasoning TEXT,
            UNIQUE(company_id, industry)
        )
        """
    )
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_company_industries_company ON company_industries(company_id)")
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS company_technologies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_id TEXT NOT NULL,
            technology TEXT NOT NULL,
            category TEXT,
            confidence REAL DEFAULT 0,
            source TEXT,
            source_url TEXT,
            observed_at TEXT,
            evidence TEXT,
            UNIQUE(company_id, technology)
        )
        """
    )
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_company_technologies_company ON company_technologies(company_id)")
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS company_locations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_id TEXT NOT NULL,
            location TEXT NOT NULL,
            location_type TEXT DEFAULT 'observed',
            confidence REAL DEFAULT 0,
            source TEXT,
            source_url TEXT,
            observed_at TEXT,
            UNIQUE(company_id, location, location_type)
        )
        """
    )
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_company_locations_company ON company_locations(company_id)")
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS company_classifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_id TEXT NOT NULL,
            classification TEXT NOT NULL,
            score REAL DEFAULT 0,
            confidence REAL DEFAULT 0,
            reasoning TEXT,
            evidence TEXT,
            observed_at TEXT,
            UNIQUE(company_id, classification)
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS contacts (
            id TEXT PRIMARY KEY,
            company_id TEXT,
            name TEXT,
            title TEXT,
            email TEXT,
            linkedin_url TEXT,
            phone TEXT,
            department TEXT,
            seniority TEXT,
            source_pipeline TEXT,
            observed_at TEXT,
            updated_at TEXT
        )
        """
    )
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_contacts_company ON contacts(company_id)")
    _ensure_column(cursor, "contacts", "buying_committee_role", "TEXT DEFAULT 'initiator'")
    _ensure_column(cursor, "contacts", "committee_pitch_angle", "TEXT")
    _ensure_column(cursor, "contacts", "committee_context", "TEXT")
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS lead_company_links (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT,
            lead_key TEXT NOT NULL,
            company_id TEXT NOT NULL,
            contact_id TEXT,
            source_pipeline TEXT,
            observed_at TEXT,
            UNIQUE(job_id, lead_key)
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS company_user_access (
            company_id TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            job_id TEXT,
            observed_at TEXT,
            PRIMARY KEY (company_id, user_id)
        )
        """
    )
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_company_user_access_user ON company_user_access(user_id, observed_at)")
    conn.commit()
    conn.close()


def _ensure_column(cursor: sqlite3.Cursor, table: str, column: str, definition: str) -> None:
    cursor.execute(f"PRAGMA table_info({table})")
    existing = {row[1] for row in cursor.fetchall()}
    if column not in existing:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


class CompanyIntelligenceStore:
    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = db_path
        init_company_intelligence_db(db_path)

    def upsert_profile(
        self,
        profile: Dict[str, Any],
        *,
        contact: Optional[Dict[str, Any]] = None,
        job_id: Optional[str] = None,
        lead_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = utc_now()
        company_id = profile["id"]
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT first_observed_at FROM companies WHERE id = ?", (company_id,))
        existing = cursor.fetchone()
        first_observed = existing["first_observed_at"] if existing else profile.get("observed_at") or now

        refresh_after = (
            datetime.utcnow() + timedelta(days=COMPANY_PROFILE_FRESHNESS_DAYS)
        ).replace(microsecond=0).isoformat() + "Z"

        cursor.execute(
            """
            INSERT INTO companies (
                id, name, primary_domain, description, industry, business_model,
                employee_count, location, technologies, classifications, confidence,
                source_pipeline, first_observed_at, last_observed_at, updated_at,
                freshness_status, refresh_after, last_refresh_reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                primary_domain = COALESCE(NULLIF(excluded.primary_domain, ''), companies.primary_domain),
                description = COALESCE(NULLIF(excluded.description, ''), companies.description),
                industry = COALESCE(NULLIF(excluded.industry, ''), companies.industry),
                business_model = COALESCE(NULLIF(excluded.business_model, ''), companies.business_model),
                employee_count = COALESCE(NULLIF(excluded.employee_count, ''), companies.employee_count),
                location = COALESCE(NULLIF(excluded.location, ''), companies.location),
                technologies = excluded.technologies,
                classifications = excluded.classifications,
                confidence = MAX(excluded.confidence, companies.confidence),
                source_pipeline = excluded.source_pipeline,
                last_observed_at = excluded.last_observed_at,
                updated_at = excluded.updated_at,
                freshness_status = excluded.freshness_status,
                refresh_after = excluded.refresh_after,
                last_refresh_reason = excluded.last_refresh_reason
            """,
            (
                company_id,
                profile.get("name") or "Unknown Company",
                profile.get("primary_domain") or "",
                profile.get("description") or "",
                profile.get("industry") or "",
                profile.get("business_model") or "",
                str(profile.get("employee_count") or profile.get("company_size") or ""),
                profile.get("location") or "",
                json.dumps(profile.get("technologies") or []),
                json.dumps(profile.get("classifications") or []),
                float(profile.get("confidence") or 0),
                profile.get("source_pipeline") or "",
                first_observed,
                profile.get("observed_at") or now,
                now,
                "fresh",
                refresh_after,
                profile.get("refresh_reason") or "pipeline_observation",
            ),
        )

        if profile.get("primary_domain"):
            cursor.execute(
                """
                INSERT INTO company_domains (company_id, domain, is_primary, source, observed_at)
                VALUES (?, ?, 1, ?, ?)
                ON CONFLICT(company_id, domain) DO UPDATE SET
                    is_primary = 1,
                    observed_at = excluded.observed_at
                """,
                (company_id, profile["primary_domain"], profile.get("source_pipeline") or "", now),
            )

        if profile.get("industry"):
            cursor.execute(
                """
                INSERT INTO company_industries (
                    company_id, industry, confidence, source, source_url, observed_at, reasoning
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(company_id, industry) DO UPDATE SET
                    confidence = MAX(excluded.confidence, company_industries.confidence),
                    source = excluded.source,
                    source_url = excluded.source_url,
                    observed_at = excluded.observed_at,
                    reasoning = excluded.reasoning
                """,
                (
                    company_id,
                    profile.get("industry") or "",
                    float(profile.get("confidence") or 0.55),
                    profile.get("source_pipeline") or "",
                    _primary_source_url(profile),
                    now,
                    "Industry inferred from pipeline, Apollo, search, or company evidence.",
                ),
            )

        for technology in profile.get("technologies") or []:
            cursor.execute(
                """
                INSERT INTO company_technologies (
                    company_id, technology, category, confidence, source, source_url, observed_at, evidence
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(company_id, technology) DO UPDATE SET
                    confidence = MAX(excluded.confidence, company_technologies.confidence),
                    source = excluded.source,
                    source_url = excluded.source_url,
                    observed_at = excluded.observed_at,
                    evidence = excluded.evidence
                """,
                (
                    company_id,
                    str(technology),
                    _technology_category(str(technology)),
                    0.62,
                    profile.get("source_pipeline") or "",
                    _primary_source_url(profile),
                    now,
                    "Detected from available website/search/social/Apollo evidence.",
                ),
            )

        if profile.get("location"):
            cursor.execute(
                """
                INSERT INTO company_locations (
                    company_id, location, location_type, confidence, source, source_url, observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(company_id, location, location_type) DO UPDATE SET
                    confidence = MAX(excluded.confidence, company_locations.confidence),
                    source = excluded.source,
                    source_url = excluded.source_url,
                    observed_at = excluded.observed_at
                """,
                (
                    company_id,
                    profile.get("location") or "",
                    "observed",
                    0.58,
                    profile.get("source_pipeline") or "",
                    _primary_source_url(profile),
                    now,
                ),
            )

        for source in profile.get("sources") or []:
            cursor.execute(
                """
                SELECT 1 FROM company_sources
                WHERE company_id = ? AND attribute = ? AND value = ? AND source_url = ?
                LIMIT 1
                """,
                (
                    company_id,
                    source.get("attribute") or "",
                    _json_or_text(source.get("value")),
                    source.get("source_url") or "",
                ),
            )
            if cursor.fetchone():
                continue
            cursor.execute(
                """
                INSERT INTO company_sources (
                    company_id, attribute, value, source, source_url, observed_at, confidence, reasoning
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    company_id,
                    source.get("attribute") or "",
                    _json_or_text(source.get("value")),
                    source.get("source") or "",
                    source.get("source_url") or "",
                    source.get("observed_at") or now,
                    float(source.get("confidence") or 0),
                    source.get("reasoning") or "",
                ),
            )

        for signal in profile.get("signals") or []:
            cursor.execute(
                """
                SELECT 1 FROM company_signals
                WHERE company_id = ? AND signal_type = ? AND description = ? AND source_url = ?
                LIMIT 1
                """,
                (
                    company_id,
                    signal.get("type") or "company_signal",
                    signal.get("description") or "",
                    signal.get("source_url") or "",
                ),
            )
            if cursor.fetchone():
                continue
            cursor.execute(
                """
                INSERT INTO company_signals (
                    company_id, signal_type, description, source, source_url,
                    observed_at, confidence, metadata
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    company_id,
                    signal.get("type") or "company_signal",
                    signal.get("description") or "",
                    signal.get("source") or "",
                    signal.get("source_url") or "",
                    signal.get("observed_at") or now,
                    float(signal.get("confidence") or 0),
                    json.dumps(signal.get("metadata") or {}),
                ),
            )

        for classification in profile.get("classifications") or []:
            cursor.execute(
                """
                INSERT INTO company_classifications (
                    company_id, classification, score, confidence, reasoning, evidence, observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(company_id, classification) DO UPDATE SET
                    score = excluded.score,
                    confidence = excluded.confidence,
                    reasoning = excluded.reasoning,
                    evidence = excluded.evidence,
                    observed_at = excluded.observed_at
                """,
                (
                    company_id,
                    classification.get("label") or "",
                    float(classification.get("score") or 0),
                    float(classification.get("confidence") or classification.get("score") or 0),
                    classification.get("reasoning") or "",
                    classification.get("evidence") or "",
                    classification.get("observed_at") or now,
                ),
            )

        contact_id = None
        if contact:
            contact_id = contact_identity(contact, company_id)
            cursor.execute(
                """
                INSERT INTO contacts (
                    id, company_id, name, title, email, linkedin_url, phone,
                    department, seniority, source_pipeline, observed_at, updated_at,
                    buying_committee_role, committee_pitch_angle, committee_context
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    company_id = excluded.company_id,
                    name = COALESCE(NULLIF(excluded.name, ''), contacts.name),
                    title = COALESCE(NULLIF(excluded.title, ''), contacts.title),
                    email = COALESCE(NULLIF(excluded.email, ''), contacts.email),
                    linkedin_url = COALESCE(NULLIF(excluded.linkedin_url, ''), contacts.linkedin_url),
                    phone = COALESCE(NULLIF(excluded.phone, ''), contacts.phone),
                    department = COALESCE(NULLIF(excluded.department, ''), contacts.department),
                    seniority = COALESCE(NULLIF(excluded.seniority, ''), contacts.seniority),
                    source_pipeline = excluded.source_pipeline,
                    updated_at = excluded.updated_at,
                    buying_committee_role = COALESCE(NULLIF(excluded.buying_committee_role, ''), contacts.buying_committee_role),
                    committee_pitch_angle = COALESCE(NULLIF(excluded.committee_pitch_angle, ''), contacts.committee_pitch_angle),
                    committee_context = COALESCE(NULLIF(excluded.committee_context, ''), contacts.committee_context)
                """,
                (
                    contact_id,
                    company_id,
                    contact.get("name") or "",
                    contact.get("title") or "",
                    contact.get("email") or "",
                    contact.get("linkedin_url") or "",
                    contact.get("phone") or contact.get("phone_number") or "",
                    contact.get("department") or "",
                    contact.get("seniority") or "",
                    profile.get("source_pipeline") or "",
                    now,
                    now,
                    contact.get("buying_committee_role") or "initiator",
                    contact.get("committee_pitch_angle") or "",
                    contact.get("committee_context") or "",
                ),
            )

        if lead_key:
            cursor.execute(
                """
                INSERT INTO lead_company_links (
                    job_id, lead_key, company_id, contact_id, source_pipeline, observed_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id, lead_key) DO UPDATE SET
                    company_id = excluded.company_id,
                    contact_id = excluded.contact_id,
                    source_pipeline = excluded.source_pipeline,
                    observed_at = excluded.observed_at
                """,
                (job_id or "", lead_key, company_id, contact_id, profile.get("source_pipeline") or "", now),
            )

        conn.commit()
        conn.close()
        return self.get_profile(company_id) or profile

    def get_profile(self, company_id: str) -> Optional[Dict[str, Any]]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM companies WHERE id = ?", (company_id,))
        row = cursor.fetchone()
        if not row:
            conn.close()
            return None
        profile = _row_to_company(row)
        profile["domains"] = _fetch_rows(cursor, "SELECT * FROM company_domains WHERE company_id = ?", (company_id,))
        profile["signals"] = _fetch_rows(cursor, "SELECT * FROM company_signals WHERE company_id = ? ORDER BY observed_at DESC LIMIT 25", (company_id,))
        profile["sources"] = _fetch_rows(cursor, "SELECT * FROM company_sources WHERE company_id = ? ORDER BY observed_at DESC LIMIT 50", (company_id,))
        profile["industries"] = _fetch_rows(cursor, "SELECT * FROM company_industries WHERE company_id = ? ORDER BY confidence DESC", (company_id,))
        profile["technology_records"] = _fetch_rows(cursor, "SELECT * FROM company_technologies WHERE company_id = ? ORDER BY confidence DESC", (company_id,))
        profile["locations"] = _fetch_rows(cursor, "SELECT * FROM company_locations WHERE company_id = ? ORDER BY confidence DESC", (company_id,))
        profile["classifications"] = _fetch_rows(cursor, "SELECT * FROM company_classifications WHERE company_id = ? ORDER BY score DESC", (company_id,))
        profile["contacts"] = _fetch_rows(cursor, "SELECT * FROM contacts WHERE company_id = ? ORDER BY updated_at DESC LIMIT 50", (company_id,))
        profile["buying_committee"] = _fetch_rows(cursor, "SELECT * FROM contacts WHERE company_id = ? ORDER BY CASE buying_committee_role WHEN 'economic_buyer' THEN 1 WHEN 'operational_evaluator' THEN 2 ELSE 3 END, updated_at DESC LIMIT 20", (company_id,))
        conn.close()
        return profile

    def get_company_buying_committee(self, company_id: str) -> List[Dict[str, Any]]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        rows = _fetch_rows(
            cursor,
            """SELECT * FROM contacts WHERE company_id = ?
               ORDER BY CASE buying_committee_role
                   WHEN 'economic_buyer' THEN 1
                   WHEN 'operational_evaluator' THEN 2
                   ELSE 3
               END, updated_at DESC LIMIT 20""",
            (company_id,),
        )
        conn.close()
        return rows

    def list_profiles(self, limit: int = 50) -> List[Dict[str, Any]]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM companies ORDER BY COALESCE(last_observed_at, updated_at) DESC LIMIT ?",
            (max(1, min(int(limit or 50), 100)),),
        )
        rows = cursor.fetchall()
        conn.close()
        return [_row_to_company(row) for row in rows]

    def grant_user_access(self, company_id: str, user_id: Optional[int], job_id: Optional[str] = None) -> None:
        if not company_id or user_id is None:
            return
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO company_user_access (company_id, user_id, job_id, observed_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(company_id, user_id) DO UPDATE SET
                job_id = COALESCE(NULLIF(excluded.job_id, ''), company_user_access.job_id),
                observed_at = excluded.observed_at
            """,
            (company_id, int(user_id), job_id or "", utc_now()),
        )
        conn.commit()
        conn.close()

    def user_has_access(self, company_id: str, user_id: int) -> bool:
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute(
            "SELECT 1 FROM company_user_access WHERE company_id = ? AND user_id = ? LIMIT 1",
            (company_id, int(user_id)),
        )
        ok = cursor.fetchone() is not None
        conn.close()
        return ok

    def list_profiles_for_user(self, user_id: int, limit: int = 50) -> List[Dict[str, Any]]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT c.*
            FROM companies c
            INNER JOIN company_user_access a ON a.company_id = c.id
            WHERE a.user_id = ?
            ORDER BY COALESCE(c.last_observed_at, c.updated_at, a.observed_at) DESC
            LIMIT ?
            """,
            (int(user_id), max(1, min(int(limit or 50), 100))),
        )
        rows = cursor.fetchall()
        conn.close()
        return [_row_to_company(row) for row in rows]


def enrich_results_with_company_intelligence(
    results: Dict[str, Any],
    *,
    icp_config: Optional[Dict[str, Any]] = None,
    user_id: Optional[int] = None,
    job_id: Optional[str] = None,
    db_path: str = DEFAULT_DB_PATH,
) -> Dict[str, Any]:
    enriched = deepcopy(results or {})
    leads = enriched.get("leads") or []
    if not isinstance(leads, list):
        return enriched

    store = CompanyIntelligenceStore(db_path)
    pipeline = enriched.get("pipeline") or enriched.get("pipeline_type") or ""
    company_ids = []
    updated_leads = []

    for lead in leads:
        if not isinstance(lead, dict):
            updated_leads.append(lead)
            continue
        profile, contact = build_company_profile_from_lead(
            lead,
            pipeline=pipeline,
            icp_config=icp_config or {},
            user_id=user_id,
        )
        if not profile:
            updated_leads.append(lead)
            continue
        link_key = lead_identity_key(lead)
        saved_profile = store.upsert_profile(profile, contact=contact, job_id=job_id, lead_key=link_key)
        store.grant_user_access(saved_profile["id"], user_id, job_id=job_id)
        compact_profile = compact_company_profile(saved_profile)
        lead = deepcopy(lead)
        lead["company_id"] = compact_profile["id"]
        lead["company_domain"] = lead.get("company_domain") or compact_profile.get("primary_domain") or ""
        lead["company_profile"] = compact_profile
        lead["company_intelligence"] = {
            "company_id": compact_profile["id"],
            "description": compact_profile.get("description", ""),
            "industry": compact_profile.get("industry", ""),
            "business_model": compact_profile.get("business_model", ""),
            "technologies": compact_profile.get("technologies", []),
            "classifications": compact_profile.get("classifications", []),
            "signals": compact_profile.get("signals", []),
            "confidence": compact_profile.get("confidence", 0),
            "last_observed_at": compact_profile.get("last_observed_at"),
        }
        company_ids.append(compact_profile["id"])
        updated_leads.append(lead)

    enriched["leads"] = updated_leads
    enriched["company_intelligence"] = {
        "version": COMPANY_INTELLIGENCE_VERSION,
        "generated_at": utc_now(),
        "companies_profiled": len(set(company_ids)),
        "company_ids": sorted(set(company_ids)),
        "mode": "evidence_consolidation",
    }
    return enriched


def build_company_profile_from_lead(
    lead: Dict[str, Any],
    *,
    pipeline: str = "",
    icp_config: Optional[Dict[str, Any]] = None,
    user_id: Optional[int] = None,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    company_name, domain, company_obj = extract_company_identity(lead)
    if not company_name and not domain:
        return None, {}
    if company_name.upper() == "N/A" and not domain:
        return None, {}

    observed_at = utc_now()
    evidence_text = collect_evidence_text(lead, company_obj, icp_config or {})
    industry = _clean_text(
        lead.get("industry")
        or lead.get("company_industry")
        or company_obj.get("industry")
        or infer_industry(evidence_text, icp_config or {})
    )
    description = _clean_text(
        lead.get("company_description")
        or company_obj.get("description")
        or company_obj.get("short_description")
        or _best_description_from_evidence(lead)
    )
    company_size = (
        lead.get("company_size")
        or company_obj.get("size")
        or company_obj.get("num_employees")
        or company_obj.get("estimated_num_employees")
        or ""
    )
    location = _clean_text(lead.get("company_location") or company_obj.get("location") or lead.get("location") or "")
    technologies = detect_technologies(evidence_text)
    classifications = classify_company(evidence_text, industry=industry, icp_config=icp_config or {}, technologies=technologies)
    signals = extract_company_signals(lead, evidence_text, pipeline=pipeline, observed_at=observed_at)
    business_model = infer_business_model(evidence_text, industry, classifications)
    confidence = profile_confidence(domain, description, industry, classifications, signals)

    company_id = company_identity(company_name, domain)
    profile = {
        "id": company_id,
        "name": company_name or _company_name_from_domain(domain),
        "primary_domain": domain,
        "description": description,
        "industry": industry,
        "business_model": business_model,
        "employee_count": company_size,
        "company_size": company_size,
        "location": location,
        "technologies": technologies,
        "classifications": classifications,
        "signals": signals,
        "sources": build_attribute_sources(lead, company_obj, classifications, signals, pipeline, observed_at),
        "confidence": confidence,
        "source_pipeline": pipeline,
        "observed_at": observed_at,
        "user_id": user_id,
        "research_plan": company_research_query_plan(company_name, domain, icp_config or {}),
    }
    contact = extract_contact(lead)
    return profile, contact


def extract_company_identity(lead: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
    company_obj = lead.get("company") if isinstance(lead.get("company"), dict) else {}
    company_name = _clean_text(
        lead.get("company_name")
        or company_obj.get("name")
        or company_obj.get("company_name")
        or (lead.get("company") if not isinstance(lead.get("company"), dict) else "")
    )
    domain = normalize_domain(
        lead.get("company_domain")
        or lead.get("domain")
        or lead.get("website")
        or company_obj.get("domain")
        or company_obj.get("primary_domain")
        or company_obj.get("website_url")
    )
    return company_name, domain, company_obj


def extract_contact(lead: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "name": _clean_text(lead.get("name") or lead.get("contact_name")),
        "title": _clean_text(lead.get("title") or lead.get("contact_title")),
        "email": _clean_text(lead.get("email")),
        "linkedin_url": _clean_text(lead.get("linkedin_url")),
        "phone": _clean_text(lead.get("phone") or lead.get("phone_number")),
        "department": _clean_text(lead.get("department")),
        "seniority": _clean_text(lead.get("seniority")),
    }


def collect_evidence_text(lead: Dict[str, Any], company_obj: Dict[str, Any], icp_config: Dict[str, Any] = None) -> str:
    """
    Collects strictly OBSERVED company facts and third-party evidence.
    CRITICAL: Does NOT include user ICP strings to prevent confirmation bias / self-fulfilling hallucination.
    """
    chunks = [
        lead.get("company"),
        lead.get("company_name"),
        lead.get("company_domain"),
        lead.get("industry"),
        lead.get("company_industry"),
        lead.get("company_description"),
        lead.get("company_raw_evidence"),
        lead.get("signal_type"),
        lead.get("signal_description"),
        lead.get("signals_found"),
        lead.get("intent_source"),
        lead.get("intent_type"),
        lead.get("intent_justification"),
        lead.get("post_context"),
        lead.get("comment_text"),
        lead.get("evidence_url"),
        company_obj,
    ]
    return " ".join(_flatten(chunks)).lower()


def classify_company(
    evidence_text: str,
    *,
    industry: str = "",
    icp_config: Dict[str, Any],
    technologies: List[str],
) -> List[Dict[str, Any]]:
    text = f"{evidence_text} {industry} {' '.join(technologies)}".lower()
    observed_at = utc_now()
    classifications = []
    for label, terms in CLASSIFICATION_TERMS.items():
        hits = [term for term in terms if term in text]
        # Require actual observed keyword evidence - never classify on user desire alone
        if not hits:
            continue
        base = 0.35 + min(len(hits) * 0.15, 0.55)
        if label.lower() in str((icp_config or {}).get("topic", "")).lower():
            base += 0.08
        score = round(min(base, 0.98), 2)
        classifications.append({
            "label": label,
            "score": score,
            "confidence": score,
            "reasoning": f"Detected from verified evidence: {', '.join(hits[:4])}",
            "evidence": ", ".join(hits[:6]),
            "observed_at": observed_at,
        })
    return sorted(classifications, key=lambda item: item["score"], reverse=True)


def detect_technologies(evidence_text: str) -> List[str]:
    detected = []
    for _, (label, terms) in TECH_KEYWORDS.items():
        if any(term in evidence_text for term in terms):
            detected.append(label)
    return sorted(set(detected))


def extract_company_signals(
    lead: Dict[str, Any],
    evidence_text: str,
    *,
    pipeline: str,
    observed_at: str,
) -> List[Dict[str, Any]]:
    signals = []
    source_url = _clean_text(lead.get("evidence_url") or lead.get("source_post") or lead.get("post_url"))
    explicit_type = _clean_text(lead.get("signal_type") or lead.get("engagement_type") or lead.get("intent_type"))
    explicit_description = _clean_text(
        lead.get("signal_description")
        or lead.get("comment_text")
        or lead.get("post_context")
        or lead.get("company_raw_evidence")
    )
    if explicit_type or explicit_description:
        signals.append({
            "type": explicit_type or "company_signal",
            "description": explicit_description[:500],
            "source": _clean_text(lead.get("intent_source") or lead.get("collector_provider") or pipeline),
            "source_url": source_url,
            "observed_at": observed_at,
            "confidence": _score_to_confidence(lead.get("intent_score") or lead.get("confidence_score") or 0.62),
            "metadata": {
                "intent_verified": bool(lead.get("intent_verified")),
                "intent_attribution": lead.get("intent_attribution"),
                "lead_status": lead.get("lead_status") or lead.get("lead_quality"),
            },
        })

    for signal_type, terms in SIGNAL_TERMS.items():
        if any(term in evidence_text for term in terms):
            if not any(signal.get("type") == signal_type for signal in signals):
                signals.append({
                    "type": signal_type,
                    "description": f"{signal_type.replace('_', ' ').title()} signal detected in available company evidence.",
                    "source": pipeline,
                    "source_url": source_url,
                    "observed_at": observed_at,
                    "confidence": 0.58,
                    "metadata": {"matched_terms": [term for term in terms if term in evidence_text][:5]},
                })
    return signals[:8]


def build_attribute_sources(
    lead: Dict[str, Any],
    company_obj: Dict[str, Any],
    classifications: List[Dict[str, Any]],
    signals: List[Dict[str, Any]],
    pipeline: str,
    observed_at: str,
) -> List[Dict[str, Any]]:
    source_url = _clean_text(lead.get("evidence_url") or lead.get("source_post") or lead.get("post_url"))
    sources = []
    for attribute, value in [
        ("name", lead.get("company_name") or company_obj.get("name") or lead.get("company")),
        ("domain", lead.get("company_domain") or company_obj.get("domain") or lead.get("website")),
        ("industry", lead.get("industry") or company_obj.get("industry")),
        ("description", lead.get("company_description") or lead.get("company_raw_evidence")),
    ]:
        if value:
            sources.append({
                "attribute": attribute,
                "value": value,
                "source": pipeline,
                "source_url": source_url,
                "observed_at": observed_at,
                "confidence": 0.7 if source_url else 0.55,
                "reasoning": "Captured from pipeline lead output.",
            })
    for signal in signals:
        sources.append({
            "attribute": f"signal:{signal.get('type')}",
            "value": signal.get("description"),
            "source": signal.get("source") or pipeline,
            "source_url": signal.get("source_url") or source_url,
            "observed_at": observed_at,
            "confidence": signal.get("confidence", 0.5),
            "reasoning": "Company-level signal normalized from pipeline evidence.",
        })
    for classification in classifications[:5]:
        sources.append({
            "attribute": f"classification:{classification.get('label')}",
            "value": classification.get("score"),
            "source": "company_intelligence",
            "source_url": source_url,
            "observed_at": observed_at,
            "confidence": classification.get("confidence", 0.5),
            "reasoning": classification.get("reasoning", ""),
        })
    return sources[:20]


def compact_company_profile(profile: Dict[str, Any]) -> Dict[str, Any]:
    classifications = profile.get("classifications") or []
    if classifications and "classification" in classifications[0]:
        classifications = [
            {
                "label": item.get("classification"),
                "score": item.get("score"),
                "confidence": item.get("confidence"),
                "reasoning": item.get("reasoning"),
                "evidence": item.get("evidence"),
            }
            for item in classifications
        ]
    signals = profile.get("signals") or []
    return {
        "id": profile.get("id"),
        "name": profile.get("name"),
        "primary_domain": profile.get("primary_domain"),
        "description": profile.get("description") or "",
        "industry": profile.get("industry") or "",
        "business_model": profile.get("business_model") or "",
        "employee_count": profile.get("employee_count") or "",
        "location": profile.get("location") or "",
        "technologies": _json_list(profile.get("technologies")),
        "industries": profile.get("industries") or [],
        "technology_records": profile.get("technology_records") or [],
        "locations": profile.get("locations") or [],
        "classifications": classifications[:8],
        "signals": [
            {
                "type": item.get("signal_type") or item.get("type"),
                "description": item.get("description"),
                "source": item.get("source"),
                "source_url": item.get("source_url"),
                "confidence": item.get("confidence"),
                "observed_at": item.get("observed_at"),
            }
            for item in signals[:6]
        ],
        "confidence": profile.get("confidence") or 0,
        "last_observed_at": profile.get("last_observed_at") or profile.get("observed_at"),
        "freshness_status": profile.get("freshness_status") or _freshness_status(profile.get("refresh_after")),
        "refresh_after": profile.get("refresh_after"),
        "last_refresh_reason": profile.get("last_refresh_reason") or "",
        "research_plan": profile.get("research_plan") or [],
        "buying_committee": [
            {
                "name": c.get("name"),
                "title": c.get("title"),
                "email": c.get("email"),
                "linkedin_url": c.get("linkedin_url"),
                "role": c.get("buying_committee_role") or "initiator",
                "pitch_angle": c.get("committee_pitch_angle") or "",
            }
            for c in (profile.get("buying_committee") or profile.get("contacts") or [])[:6]
        ],
    }


def company_research_query_plan(company_name: str, domain: str, icp_config: Dict[str, Any]) -> List[Dict[str, str]]:
    anchor = company_name or domain
    if not anchor:
        return []
    topic = _clean_text(icp_config.get("topic"))
    domain_filter = f" site:{domain}" if domain else ""
    return [
        {"area": "overview", "query": f'"{anchor}" what does the company do'},
        {"area": "website", "query": f'"{anchor}" about products pricing customers{domain_filter}'},
        {"area": "funding", "query": f'"{anchor}" funding investment growth'},
        {"area": "hiring", "query": f'"{anchor}" careers hiring open roles'},
        {"area": "technology", "query": f'"{anchor}" technology stack integrations {topic}'.strip()},
        {"area": "recent_activity", "query": f'"{anchor}" latest news product launch partnership'},
    ]


def infer_business_model(evidence_text: str, industry: str, classifications: List[Dict[str, Any]]) -> str:
    text = f"{evidence_text} {industry}".lower()
    labels = {item.get("label", "").lower(): item.get("score", 0) for item in classifications}
    if "marketplace" in text:
        return "Marketplace"
    if labels.get("saas", 0) >= 0.5 or "subscription" in text:
        return "Subscription SaaS"
    if "agency" in text or "consulting" in text or "services" in text:
        return "Services"
    if labels.get("e-commerce", 0) >= 0.5 or labels.get("merchant", 0) >= 0.5:
        return "Commerce"
    if labels.get("b2b", 0) >= 0.5:
        return "B2B"
    return ""


def infer_industry(evidence_text: str, icp_config: Dict[str, Any]) -> str:
    domains = _split_csv(icp_config.get("domains") or icp_config.get("industries"))
    for item in domains:
        if item.lower() in evidence_text:
            return item
    for label in ("healthcare", "manufacturing", "real estate", "software", "fintech", "retail", "education"):
        if label in evidence_text:
            return label.title()
    return domains[0] if domains else ""


def profile_confidence(
    domain: str,
    description: str,
    industry: str,
    classifications: List[Dict[str, Any]],
    signals: List[Dict[str, Any]],
) -> float:
    score = 0.35
    if domain:
        score += 0.16
    if description:
        score += 0.12
    if industry:
        score += 0.1
    if classifications:
        score += min(max(item.get("score", 0) for item in classifications) * 0.15, 0.15)
    if signals:
        score += min(len(signals) * 0.04, 0.12)
    return round(min(score, 0.94), 2)


def lead_identity_key(lead: Dict[str, Any]) -> str:
    contact = extract_contact(lead)
    company_name, domain, _ = extract_company_identity(lead)
    base = contact.get("email") or contact.get("linkedin_url") or f"{contact.get('name')}|{company_name}|{domain}"
    return hashlib.sha1(base.lower().encode("utf-8")).hexdigest()[:16]


def company_identity(company_name: str, domain: str) -> str:
    base = normalize_domain(domain) or _clean_text(company_name).lower()
    digest = hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]
    return f"co_{digest}"


def contact_identity(contact: Dict[str, Any], company_id: str) -> str:
    base = contact.get("email") or contact.get("linkedin_url") or f"{contact.get('name')}|{company_id}"
    digest = hashlib.sha1(str(base).lower().encode("utf-8")).hexdigest()[:16]
    return f"ct_{digest}"


def normalize_domain(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw or raw.upper() == "N/A":
        return ""
    if "://" not in raw:
        raw = f"https://{raw}"
    try:
        host = urlparse(raw).netloc.lower().split("@")[-1].split(":")[0]
    except Exception:
        host = raw.lower()
    if host.startswith("www."):
        host = host[4:]
    if not host or "." not in host or "linkedin.com" in host:
        return ""
    return host.split("/", 1)[0]


def _company_name_from_domain(domain: str) -> str:
    base = (domain or "").split(".", 1)[0]
    return re.sub(r"[-_]+", " ", base).title()


def _best_description_from_evidence(lead: Dict[str, Any]) -> str:
    for key in ("signal_description", "company_raw_evidence", "post_context", "comment_text"):
        text = _clean_text(lead.get(key))
        if len(text) >= 24:
            return text[:500]
    return ""


def _score_to_confidence(value: Any) -> float:
    try:
        score = float(value)
    except Exception:
        return 0.55
    if score > 1:
        score = score / 100
    return round(max(0.35, min(score, 0.95)), 2)


def _row_to_company(row: sqlite3.Row) -> Dict[str, Any]:
    data = dict(row)
    data["technologies"] = _json_list(data.get("technologies"))
    data["classifications"] = _json_list(data.get("classifications"))
    data["freshness_status"] = data.get("freshness_status") or _freshness_status(data.get("refresh_after"))
    return data


def _freshness_status(refresh_after: Any) -> str:
    text = str(refresh_after or "")
    if not text:
        return "unknown"
    try:
        deadline = datetime.fromisoformat(text.replace("Z", ""))
    except Exception:
        return "unknown"
    return "stale" if datetime.utcnow() >= deadline else "fresh"


def _fetch_rows(cursor: sqlite3.Cursor, query: str, values: tuple) -> List[Dict[str, Any]]:
    cursor.execute(query, values)
    return [dict(row) for row in cursor.fetchall()]


def _json_list(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value
    if not value:
        return []
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, list) else []
    except Exception:
        return []


def _json_or_text(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value or "")


def _primary_source_url(profile: Dict[str, Any]) -> str:
    for source in profile.get("sources") or []:
        if source.get("source_url"):
            return str(source.get("source_url"))
    for signal in profile.get("signals") or []:
        if signal.get("source_url"):
            return str(signal.get("source_url"))
    return ""


def _technology_category(technology: str) -> str:
    text = technology.lower()
    if text in {"react", "node.js", "python"}:
        return "application_stack"
    if text in {"aws", "azure", "google cloud", "kubernetes"}:
        return "infrastructure"
    if text in {"salesforce", "hubspot"}:
        return "gtm_stack"
    if text in {"stripe", "shopify"}:
        return "commerce"
    if text in {"snowflake", "databricks"}:
        return "data_stack"
    if text == "openai":
        return "ai_stack"
    return "detected"


def _flatten(values: Iterable[Any]) -> List[str]:
    output = []
    for value in values:
        if isinstance(value, dict):
            output.extend(_flatten(value.values()))
        elif isinstance(value, list):
            output.extend(_flatten(value))
        elif value:
            output.append(str(value))
    return output


def _split_csv(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [part.strip() for part in str(value or "").split(",") if part.strip()]


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return ""
    text = re.sub(r"\s+", " ", str(value)).strip()
    return "" if text.upper() in {"N/A", "NONE", "NULL"} else text
