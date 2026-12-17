"""
Governance, Suppression, Quota & Usage Telemetry Ledger
=======================================================
Centralizes enterprise governance & observability guarantees:
1. Global & per-tenant email Suppression / Opt-Out List (`suppression_list` table).
2. Tiered quota checks & concurrent pipeline job limits per customer.
3. Structured `api_usage` and `governance_audit_logs` tables in users.db.
4. System readiness diagnostics (DB write probe, disk free check, provider readiness).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from backend.app.core.db_paths import DATA_DIR, USERS_DB_PATH
from backend.app.core import subscription_manager

logger = logging.getLogger(__name__)


def init_governance_db(db_path: str = USERS_DB_PATH) -> None:
    """Ensure governance, suppression, and audit tables exist."""
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS suppression_list (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            email TEXT NOT NULL,
            reason TEXT DEFAULT 'opt_out',
            source TEXT DEFAULT 'manual',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, email)
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_suppression_email ON suppression_list(email)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_suppression_user ON suppression_list(user_id)")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS governance_audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            action TEXT NOT NULL,
            resource_type TEXT,
            resource_id TEXT,
            outcome TEXT DEFAULT 'allowed',
            details TEXT,
            request_id TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_gov_audit_user ON governance_audit_logs(user_id, created_at)")

    conn.commit()
    conn.close()


def log_governance_event(
    *,
    user_id: Optional[int],
    action: str,
    resource_type: str = "",
    resource_id: str = "",
    outcome: str = "allowed",
    details: Optional[Dict[str, Any]] = None,
    request_id: str = "",
    db_path: str = USERS_DB_PATH,
) -> None:
    """Append an immutable audit record for compliance & security traceability."""
    try:
        init_governance_db(db_path)
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO governance_audit_logs
            (user_id, action, resource_type, resource_id, outcome, details, request_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                action,
                resource_type,
                resource_id,
                outcome,
                json.dumps(details or {}, default=str),
                request_id or "",
            ),
        )
        conn.commit()
        conn.close()
    except Exception as exc:
        logger.warning(f"Audit log write skipped: {exc}")


def record_api_usage(
    *,
    user_id: int,
    endpoint: str,
    cost: float = 0.0,
    db_path: str = USERS_DB_PATH,
) -> None:
    """Populate the api_usage ledger per user and endpoint."""
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO api_usage (user_id, endpoint, cost) VALUES (?, ?, ?)",
            (int(user_id), endpoint, round(float(cost or 0.0), 6)),
        )
        conn.commit()
        conn.close()
    except Exception as exc:
        logger.debug(f"record_api_usage skipped: {exc}")


def add_suppression(
    *,
    email: str,
    user_id: Optional[int] = None,
    reason: str = "opt_out",
    source: str = "manual",
    db_path: str = USERS_DB_PATH,
) -> Dict[str, Any]:
    """Suppress an email (global if user_id is None, else tenant-scoped)."""
    clean_email = (email or "").strip().lower()
    if not clean_email or "@" not in clean_email:
        raise ValueError("Valid email address required for suppression")
    init_governance_db(db_path)
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT OR REPLACE INTO suppression_list (user_id, email, reason, source)
        VALUES (?, ?, ?, ?)
        """,
        (user_id, clean_email, reason or "opt_out", source or "manual"),
    )
    conn.commit()
    conn.close()
    log_governance_event(
        user_id=user_id,
        action="email_suppressed",
        resource_type="email",
        resource_id=clean_email,
        details={"reason": reason, "source": source},
        db_path=db_path,
    )
    return {"email": clean_email, "reason": reason, "source": source, "scope": "global" if user_id is None else "user"}


def remove_suppression(email: str, user_id: int, db_path: str = USERS_DB_PATH) -> int:
    clean_email = (email or "").strip().lower()
    init_governance_db(db_path)
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute(
        "DELETE FROM suppression_list WHERE LOWER(email) = ? AND user_id = ?",
        (clean_email, int(user_id)),
    )
    deleted = cursor.rowcount
    conn.commit()
    conn.close()
    return deleted


def is_email_suppressed(email: str, user_id: Optional[int] = None, db_path: str = USERS_DB_PATH) -> Tuple[bool, str]:
    """Check whether recipient email is suppressed globally or for this tenant."""
    clean_email = (email or "").strip().lower()
    if not clean_email:
        return True, "empty_email"
    init_governance_db(db_path)
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    if user_id is not None:
        cursor.execute(
            "SELECT reason FROM suppression_list WHERE LOWER(email) = ? AND (user_id IS NULL OR user_id = ?) LIMIT 1",
            (clean_email, int(user_id)),
        )
    else:
        cursor.execute(
            "SELECT reason FROM suppression_list WHERE LOWER(email) = ? AND user_id IS NULL LIMIT 1",
            (clean_email,),
        )
    row = cursor.fetchone()
    conn.close()
    if row:
        return True, str(row[0] or "suppressed")
    return False, ""


def list_suppressions(user_id: int, limit: int = 100, db_path: str = USERS_DB_PATH) -> List[Dict[str, Any]]:
    init_governance_db(db_path)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT id, user_id, email, reason, source, created_at
        FROM suppression_list
        WHERE user_id = ? OR user_id IS NULL
        ORDER BY created_at DESC
        LIMIT ?
        """,
        (int(user_id), max(1, min(int(limit or 100), 500))),
    )
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def get_monthly_email_usage(user_id: int, db_path: str = USERS_DB_PATH) -> Dict[str, Any]:
    """Compute customer's current-month sent emails + tier limits from users.db."""
    month_prefix = datetime.utcnow().strftime("%Y-%m")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute("SELECT subscription_tier FROM users WHERE id = ?", (int(user_id),))
    user_row = cursor.fetchone()
    tier = ((user_row["subscription_tier"] if user_row else "starter") or "starter").lower()
    if tier == "free":
        tier = "starter"
    tier_cfg = subscription_manager.TIER_CONFIG.get(tier, subscription_manager.TIER_CONFIG["starter"])

    cursor.execute(
        """
        SELECT COUNT(*) FROM api_usage
        WHERE user_id = ? AND endpoint = 'email_send' AND strftime('%Y-%m', timestamp) = ?
        """,
        (int(user_id), month_prefix),
    )
    monthly_used = int(cursor.fetchone()[0])

    today_prefix = datetime.utcnow().strftime("%Y-%m-%d")
    cursor.execute(
        """
        SELECT COUNT(*) FROM api_usage
        WHERE user_id = ? AND endpoint = 'email_send' AND date(timestamp) = ?
        """,
        (int(user_id), today_prefix),
    )
    daily_used = int(cursor.fetchone()[0])
    conn.close()

    monthly_limit = int(tier_cfg.get("monthly_email_limit", 50))
    daily_limit = int(tier_cfg.get("daily_batch_size", 15))
    return {
        "tier": tier,
        "monthly_used": monthly_used,
        "monthly_limit": monthly_limit,
        "monthly_remaining": max(0, monthly_limit - monthly_used),
        "daily_used": daily_used,
        "daily_limit": daily_limit,
        "daily_remaining": max(0, daily_limit - daily_used),
    }


def check_send_quota_or_raise(user_id: int, count: int = 1, db_path: str = USERS_DB_PATH) -> Dict[str, Any]:
    """Enforce monthly & daily email limits before dispatching outbound email."""
    usage = get_monthly_email_usage(user_id, db_path=db_path)
    if usage["monthly_used"] + count > usage["monthly_limit"]:
        raise PermissionError(
            f"Monthly email quota reached ({usage['monthly_used']}/{usage['monthly_limit']} on {usage['tier'].upper()} tier). Upgrade in Settings to send more."
        )
    if usage["daily_used"] + count > usage["daily_limit"]:
        raise PermissionError(
            f"Daily sending limit reached ({usage['daily_used']}/{usage['daily_limit']}/day on {usage['tier'].upper()} tier) to protect domain reputation."
        )
    return usage


def check_concurrent_pipeline_jobs(
    user_id: int,
    max_active: int = 3,
    db_path: str = USERS_DB_PATH,
) -> Tuple[bool, int]:
    """Limit concurrent queued/running pipeline jobs per tenant to guard compute & API credits."""
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT COUNT(*) FROM pipeline_jobs
        WHERE user_id = ? AND status IN ('queued', 'running')
        """,
        (int(user_id),),
    )
    active = int(cursor.fetchone()[0])
    conn.close()
    return active < max_active, active


def system_readiness_snapshot(db_path: str = USERS_DB_PATH) -> Dict[str, Any]:
    """Probe SQLite connectivity, disk space, and provider keys for /api/health & observability."""
    db_ok = False
    try:
        conn = sqlite3.connect(db_path, timeout=3)
        conn.execute("SELECT 1")
        conn.close()
        db_ok = True
    except Exception:
        db_ok = False

    free_mb = 0.0
    try:
        free_mb = round(shutil.disk_usage(str(DATA_DIR)).free / (1024 * 1024), 1)
    except Exception:
        pass

    providers = {
        "apollo": bool(os.getenv("APOLLO_API_KEY")),
        "serper": bool(os.getenv("SERPER_API_KEY")),
        "serpapi": bool(os.getenv("SERPAPI_API_KEY")),
        "apify": bool(os.getenv("APIFY_API_TOKEN")),
        "openai": bool(os.getenv("OPENAI_API_KEY")),
        "groq": bool(os.getenv("GROQ_API_KEY")),
    }
    return {
        "database_ok": db_ok,
        "disk_free_mb": free_mb,
        "disk_low_warning": free_mb < 100.0,
        "providers_configured": providers,
    }


def get_user_observability_summary(user_id: int, db_path: str = USERS_DB_PATH) -> Dict[str, Any]:
    """Return customer-scoped telemetry, quality rejection audit stats, and usage ledger."""
    init_governance_db(db_path)
    usage = get_monthly_email_usage(user_id, db_path=db_path)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    cursor.execute(
        """
        SELECT status, COUNT(*) AS cnt FROM pipeline_jobs
        WHERE user_id = ? GROUP BY status
        """,
        (int(user_id),),
    )
    job_counts = {r["status"]: r["cnt"] for r in cursor.fetchall()}

    cursor.execute(
        """
        SELECT results FROM pipeline_jobs
        WHERE user_id = ? AND status = 'completed' AND results IS NOT NULL
        ORDER BY COALESCE(completed_at, created_at) DESC LIMIT 20
        """,
        (int(user_id),),
    )
    total_verified = 0
    total_ready = 0
    total_retries = 0
    rejection_totals: Dict[str, int] = {}
    for row in cursor.fetchall():
        try:
            res = json.loads(row["results"]) if isinstance(row["results"], str) else (row["results"] or {})
        except Exception:
            continue
        audit = res.get("agentic_audit") or {}
        total_retries += int(audit.get("retries_executed") or 0)
        total_ready += int(audit.get("ready_to_engage_count") or 0)
        total_verified += len(res.get("leads") or [])
        for k, v in (audit.get("rejection_breakdown") or {}).items():
            rejection_totals[k] = rejection_totals.get(k, 0) + int(v or 0)

    cursor.execute(
        """
        SELECT COALESCE(SUM(cost), 0) AS total_cost, COUNT(*) AS events
        FROM api_usage WHERE user_id = ?
        """,
        (int(user_id),),
    )
    usage_row = cursor.fetchone()

    cursor.execute(
        """
        SELECT action, resource_type, resource_id, outcome, details, created_at
        FROM governance_audit_logs WHERE user_id = ?
        ORDER BY created_at DESC LIMIT 15
        """,
        (int(user_id),),
    )
    recent_audit = [dict(r) for r in cursor.fetchall()]
    conn.close()

    return {
        "status": "success",
        "quota": usage,
        "jobs": job_counts,
        "agentic_quality": {
            "recent_verified_leads": total_verified,
            "ready_to_engage": total_ready,
            "self_correction_retries": total_retries,
            "filtered_defects": rejection_totals,
        },
        "usage_ledger": {
            "total_events": int(usage_row["events"]) if usage_row else 0,
            "tracked_cost_usd": round(float(usage_row["total_cost"] or 0.0), 4) if usage_row else 0.0,
        },
        "recent_audit_events": recent_audit,
        "suppressed_contacts_count": len(list_suppressions(user_id, limit=500, db_path=db_path)),
    }
