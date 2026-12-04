"""
Autonomous revenue workflow orchestration.

This module connects the existing lead generation, revenue scoring, email
drafting, engagement tracking, reply classification, optional voice follow-up,
meeting booking, CRM sync, and learning-loop stages into one persisted run.
It intentionally uses only local state and standard library code so importing
the FastAPI app does not trigger external provider clients.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from statistics import mean
from typing import Any, Dict, Iterable, List, Optional, Tuple


from backend.app.core.db_paths import USERS_DB_PATH

WORKFLOW_VERSION = "2026.06.19"
DEFAULT_DB_PATH = os.getenv("AUTONOMOUS_WORKFLOW_DB", USERS_DB_PATH)

STAGE_ORDER = [
    ("generate_leads", "Generate leads"),
    ("dedupe_score", "Deduplicate + score"),
    ("next_best_action", "Decide next best action"),
    ("personalized_email", "Generate personalized email"),
    ("approval_send", "Human approval / auto-send email"),
    ("track_engagement", "Track opens, clicks, replies"),
    ("reply_classification", "AI reply classification"),
    ("voice_assistant", "Voice assistant for warm leads only"),
    ("meeting_booking", "Meeting booking"),
    ("crm_update", "CRM update"),
    ("learning_loop", "Learning loop"),
]

VOICE_PROVIDER_DEFAULT = "twilio_openai_realtime"
VOICE_MIN_SCORE_DEFAULT = int(os.getenv("VOICE_MIN_REVENUE_SCORE", "72") or 72)

POSITIVE_REPLY_TERMS = (
    "interested",
    "sounds good",
    "tell me more",
    "send more",
    "learn more",
    "worth discussing",
    "let's talk",
    "lets talk",
)
MEETING_REPLY_TERMS = (
    "book",
    "calendar",
    "schedule",
    "meeting",
    "call",
    "demo",
    "available",
    "next week",
)
NEGATIVE_REPLY_TERMS = (
    "not interested",
    "unsubscribe",
    "remove me",
    "do not contact",
    "stop emailing",
    "no thanks",
    "not a fit",
)
OBJECTION_TERMS = (
    "budget",
    "price",
    "pricing",
    "too expensive",
    "already use",
    "already using",
    "contract",
    "timing",
    "not now",
)
OOO_TERMS = (
    "out of office",
    "ooo",
    "away from office",
    "on vacation",
    "annual leave",
)


def utc_now() -> str:
    return datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def init_autonomous_workflow_db(db_path: str = DEFAULT_DB_PATH) -> None:
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS autonomous_workflows (
            id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            job_id TEXT NOT NULL,
            status TEXT NOT NULL,
            draft_file_id TEXT,
            voice_enabled INTEGER DEFAULT 0,
            auto_send_enabled INTEGER DEFAULT 0,
            config TEXT,
            summary TEXT,
            stages TEXT,
            leads TEXT,
            created_at TEXT,
            updated_at TEXT
        )
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_autonomous_workflows_user
        ON autonomous_workflows(user_id, created_at)
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS autonomous_events (
            id TEXT PRIMARY KEY,
            workflow_id TEXT NOT NULL,
            lead_key TEXT,
            event_type TEXT NOT NULL,
            metadata TEXT,
            created_at TEXT
        )
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_autonomous_events_workflow
        ON autonomous_events(workflow_id, created_at)
        """
    )
    conn.commit()
    conn.close()


def create_workflow_run(
    *,
    user_id: int,
    job_id: str,
    pipeline_type: str,
    results: Dict[str, Any],
    job_config: Optional[Dict[str, Any]] = None,
    options: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Create an in-memory workflow record from completed pipeline results."""
    options = _normalize_options(options or {})
    job_config = job_config or {}
    source_leads = [lead for lead in (results or {}).get("leads", []) if isinstance(lead, dict)]
    unique_leads, duplicates_removed = dedupe_leads(source_leads)
    workflow_id = f"aw_{uuid.uuid4().hex[:12]}"
    now = utc_now()

    lead_states = [
        _build_lead_state(lead, pipeline_type, options)
        for lead in unique_leads
    ]

    workflow = {
        "id": workflow_id,
        "version": WORKFLOW_VERSION,
        "user_id": user_id,
        "job_id": job_id,
        "pipeline_type": pipeline_type,
        "status": "email_pending" if options["generate_email"] else "ready",
        "draft_file_id": None,
        "voice_enabled": options["enable_voice_assistant"],
        "auto_send_enabled": options["auto_send_email"],
        "config": {
            **job_config,
            "pipeline_type": pipeline_type,
            "generate_email": options["generate_email"],
            "require_approval": options["require_approval"],
            "auto_send_email": options["auto_send_email"],
            "enable_voice_assistant": options["enable_voice_assistant"],
            "voice_provider": options["voice_provider"],
            "voice_min_revenue_score": options["voice_min_revenue_score"],
            "tracking_enabled": options["tracking_enabled"],
            "public_base_url": options.get("public_base_url") or "",
        },
        "summary": {},
        "stages": [],
        "leads": lead_states,
        "created_at": now,
        "updated_at": now,
        "source": {
            "input_leads": len(source_leads),
            "duplicates_removed": duplicates_removed,
            "revenue_intelligence_version": (results or {}).get("revenue_intelligence", {}).get("version"),
        },
    }
    refresh_workflow_summary(workflow)
    return workflow


def save_workflow(workflow: Dict[str, Any], db_path: str = DEFAULT_DB_PATH) -> Dict[str, Any]:
    init_autonomous_workflow_db(db_path)
    workflow = deepcopy(workflow)
    workflow["updated_at"] = utc_now()
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO autonomous_workflows (
            id, user_id, job_id, status, draft_file_id, voice_enabled,
            auto_send_enabled, config, summary, stages, leads, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            status = excluded.status,
            draft_file_id = excluded.draft_file_id,
            voice_enabled = excluded.voice_enabled,
            auto_send_enabled = excluded.auto_send_enabled,
            config = excluded.config,
            summary = excluded.summary,
            stages = excluded.stages,
            leads = excluded.leads,
            updated_at = excluded.updated_at
        """,
        (
            workflow["id"],
            workflow["user_id"],
            workflow["job_id"],
            workflow.get("status", "ready"),
            workflow.get("draft_file_id"),
            1 if workflow.get("voice_enabled") else 0,
            1 if workflow.get("auto_send_enabled") else 0,
            json.dumps(workflow.get("config", {})),
            json.dumps(workflow.get("summary", {})),
            json.dumps(workflow.get("stages", [])),
            json.dumps(workflow.get("leads", [])),
            workflow.get("created_at") or utc_now(),
            workflow["updated_at"],
        ),
    )
    conn.commit()
    conn.close()
    return workflow


def get_workflow(
    workflow_id: str,
    user_id: Optional[int] = None,
    db_path: str = DEFAULT_DB_PATH,
) -> Optional[Dict[str, Any]]:
    init_autonomous_workflow_db(db_path)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    if user_id is None:
        cursor.execute("SELECT * FROM autonomous_workflows WHERE id = ?", (workflow_id,))
    else:
        cursor.execute(
            "SELECT * FROM autonomous_workflows WHERE id = ? AND user_id = ?",
            (workflow_id, user_id),
        )
    row = cursor.fetchone()
    conn.close()
    return _row_to_workflow(row) if row else None


def list_workflows(
    user_id: int,
    limit: int = 20,
    db_path: str = DEFAULT_DB_PATH,
) -> List[Dict[str, Any]]:
    init_autonomous_workflow_db(db_path)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT * FROM autonomous_workflows
        WHERE user_id = ?
        ORDER BY created_at DESC
        LIMIT ?
        """,
        (user_id, limit),
    )
    rows = cursor.fetchall()
    conn.close()
    return [_row_to_workflow(row) for row in rows]


def attach_drafts_to_workflow(
    workflow: Dict[str, Any],
    drafts: List[Dict[str, Any]],
    draft_result: Optional[Dict[str, Any]] = None,
    public_base_url: str = "",
) -> Dict[str, Any]:
    workflow = deepcopy(workflow)
    draft_result = draft_result or {}
    draft_by_email = {
        _clean_email(draft.get("to_email")): draft
        for draft in drafts or []
        if _clean_email(draft.get("to_email"))
    }
    draft_by_name_company = {
        f"{_clean_text(draft.get('lead_name')).lower()}|{_clean_text(draft.get('lead_company')).lower()}": draft
        for draft in drafts or []
    }

    for lead in workflow.get("leads", []):
        draft = draft_by_email.get(_clean_email(lead.get("email")))
        if not draft:
            key = f"{_clean_text(lead.get('name')).lower()}|{_clean_text(lead.get('company')).lower()}"
            draft = draft_by_name_company.get(key)
        if not draft:
            if not _present(lead.get("email")):
                lead["email_status"] = "needs_email"
            continue

        lead["draft_id"] = draft.get("id")
        lead["email_status"] = "draft_ready" if draft.get("status") == "draft" else draft.get("status", "draft_ready")
        lead["tracking"] = _tracking_payload(lead, public_base_url or workflow.get("config", {}).get("public_base_url", ""))

    workflow["draft_file_id"] = Path(str(draft_result.get("drafts_file") or workflow["id"])).stem
    workflow["status"] = "awaiting_email_approval" if workflow.get("config", {}).get("require_approval", True) else "email_ready_to_send"
    workflow["email_draft_result"] = draft_result
    refresh_workflow_summary(workflow)
    return workflow


def apply_send_result(
    workflow: Dict[str, Any],
    send_result: Optional[Dict[str, Any]] = None,
    drafts: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    workflow = deepcopy(workflow)
    send_result = send_result or {}
    if drafts:
        workflow = sync_draft_statuses(workflow, drafts, persist=False) or workflow
    else:
        if send_result.get("sent", 0) > 0:
            for lead in workflow.get("leads", []):
                if lead.get("email_status") == "draft_ready":
                    lead["email_status"] = "sent"
                    lead["email_sent_at"] = utc_now()
    workflow["send_result"] = send_result
    workflow["status"] = "engagement_tracking"
    refresh_workflow_summary(workflow)
    return workflow


def sync_draft_statuses(
    workflow_or_id: Any,
    drafts: List[Dict[str, Any]],
    *,
    user_id: Optional[int] = None,
    persist: bool = True,
    db_path: str = DEFAULT_DB_PATH,
) -> Optional[Dict[str, Any]]:
    workflow = (
        deepcopy(workflow_or_id)
        if isinstance(workflow_or_id, dict)
        else get_workflow(str(workflow_or_id), user_id=user_id, db_path=db_path)
    )
    if not workflow:
        return None

    status_by_draft_id = {
        draft.get("id"): draft
        for draft in drafts or []
        if draft.get("id")
    }
    for lead in workflow.get("leads", []):
        draft = status_by_draft_id.get(lead.get("draft_id"))
        if not draft:
            continue
        lead["email_status"] = draft.get("status") or lead.get("email_status")
        if draft.get("sent_at"):
            lead["email_sent_at"] = draft["sent_at"]
        if draft.get("error"):
            lead["email_error"] = draft["error"]

    refresh_workflow_summary(workflow)
    if persist:
        return save_workflow(workflow, db_path=db_path)
    return workflow


def record_draft_event(
    workflow_id: str,
    *,
    user_id: int,
    draft_id: str,
    event_type: str,
    metadata: Optional[Dict[str, Any]] = None,
    db_path: str = DEFAULT_DB_PATH,
) -> Optional[Dict[str, Any]]:
    workflow = get_workflow(workflow_id, user_id=user_id, db_path=db_path)
    if not workflow:
        return None
    lead = _find_lead(workflow, draft_id=draft_id)
    if not lead:
        return workflow
    return record_event(
        workflow_id,
        user_id=user_id,
        lead_key=lead["lead_key"],
        event_type=event_type,
        metadata=metadata or {},
        db_path=db_path,
    )


def record_event(
    workflow_id: str,
    *,
    user_id: Optional[int] = None,
    lead_key: Optional[str] = None,
    event_type: str,
    metadata: Optional[Dict[str, Any]] = None,
    db_path: str = DEFAULT_DB_PATH,
) -> Dict[str, Any]:
    workflow = get_workflow(workflow_id, user_id=user_id, db_path=db_path)
    if not workflow:
        raise KeyError("workflow_not_found")
    metadata = metadata or {}
    lead = _find_lead(workflow, lead_key=lead_key) if lead_key else None
    if not lead:
        raise KeyError("lead_not_found")

    event_type = str(event_type or "").strip().lower()
    if event_type in {"open", "email_open"}:
        lead["opens"] = int(lead.get("opens") or 0) + 1
        lead["email_status"] = "engaged"
    elif event_type in {"click", "email_click"}:
        lead["clicks"] = int(lead.get("clicks") or 0) + 1
        lead["email_status"] = "engaged"
    elif event_type in {"sent", "email_sent"}:
        lead["email_status"] = "sent"
        lead["email_sent_at"] = metadata.get("sent_at") or utc_now()
    elif event_type == "reply":
        lead["replies"] = int(lead.get("replies") or 0) + 1
        lead["reply_classification"] = classify_reply(
            metadata.get("body") or metadata.get("reply_body") or "",
            metadata.get("subject") or "",
        )
        lead["email_status"] = "replied"
        lead["next_best_action"] = lead["reply_classification"].get("next_action", lead.get("next_best_action"))
    elif event_type == "meeting_booked":
        lead["meeting_status"] = "booked"
        lead["meeting"] = metadata
    elif event_type == "crm_synced":
        lead["crm_status"] = "synced"
        lead["crm"] = metadata
    elif event_type.startswith("voice_"):
        lead["voice_status"] = event_type.replace("voice_", "") or lead.get("voice_status")
        lead["voice"] = {**(lead.get("voice") or {}), **metadata}

    _add_event_to_db(workflow_id, lead.get("lead_key"), event_type, metadata, db_path=db_path)
    _refresh_voice_status(lead, workflow.get("config", {}))
    workflow["status"] = _workflow_status_from_leads(workflow.get("leads", []), workflow.get("config", {}))
    refresh_workflow_summary(workflow)
    return save_workflow(workflow, db_path=db_path)


def record_tracking_event(
    tracking_id: str,
    event_type: str,
    metadata: Optional[Dict[str, Any]] = None,
    db_path: str = DEFAULT_DB_PATH,
) -> Optional[Dict[str, Any]]:
    workflow, lead = find_by_tracking_id(tracking_id, db_path=db_path)
    if not workflow or not lead:
        return None
    return record_event(
        workflow["id"],
        user_id=workflow["user_id"],
        lead_key=lead["lead_key"],
        event_type=event_type,
        metadata=metadata or {},
        db_path=db_path,
    )


def find_by_tracking_id(
    tracking_id: str,
    db_path: str = DEFAULT_DB_PATH,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    tracking_id = str(tracking_id or "").strip()
    if not tracking_id:
        return None, None
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM autonomous_workflows ORDER BY created_at DESC")
    rows = cursor.fetchall()
    conn.close()
    for row in rows:
        workflow = _row_to_workflow(row)
        for lead in workflow.get("leads", []):
            tracking = lead.get("tracking") or {}
            if tracking_id in {tracking.get("open_id"), tracking.get("click_id")}:
                return workflow, lead
    return None, None


def queue_voice_candidates(
    workflow_id: str,
    *,
    user_id: int,
    enable_voice: bool = True,
    voice_min_revenue_score: Optional[int] = None,
    voice_provider: Optional[str] = None,
    db_path: str = DEFAULT_DB_PATH,
) -> Dict[str, Any]:
    workflow = get_workflow(workflow_id, user_id=user_id, db_path=db_path)
    if not workflow:
        raise KeyError("workflow_not_found")
    workflow["voice_enabled"] = bool(enable_voice)
    workflow["config"]["enable_voice_assistant"] = bool(enable_voice)
    if voice_min_revenue_score is not None:
        workflow["config"]["voice_min_revenue_score"] = int(voice_min_revenue_score)
    if voice_provider:
        workflow["config"]["voice_provider"] = voice_provider
    for lead in workflow.get("leads", []):
        _refresh_voice_status(lead, workflow.get("config", {}))
    refresh_workflow_summary(workflow)
    return save_workflow(workflow, db_path=db_path)


def classify_reply(body: str, subject: str = "") -> Dict[str, Any]:
    text = f"{subject or ''}\n{body or ''}".lower()
    terms = lambda items: [term for term in items if term in text]

    if terms(OOO_TERMS):
        intent = "out_of_office"
        sentiment = "neutral"
        next_action = "pause_until_return"
    elif terms(NEGATIVE_REPLY_TERMS):
        intent = "not_interested"
        sentiment = "negative"
        next_action = "stop_sequence"
    elif terms(MEETING_REPLY_TERMS):
        intent = "meeting_request"
        sentiment = "positive"
        next_action = "book_meeting"
    elif terms(POSITIVE_REPLY_TERMS):
        intent = "interested"
        sentiment = "positive"
        next_action = "send_follow_up_info"
    elif terms(OBJECTION_TERMS):
        intent = "objection"
        sentiment = "neutral"
        next_action = "handle_objection"
    elif "?" in text:
        intent = "need_info"
        sentiment = "neutral"
        next_action = "answer_question"
    else:
        intent = "unknown"
        sentiment = "neutral"
        next_action = "manual_review"

    matched = (
        terms(MEETING_REPLY_TERMS)
        + terms(POSITIVE_REPLY_TERMS)
        + terms(NEGATIVE_REPLY_TERMS)
        + terms(OBJECTION_TERMS)
        + terms(OOO_TERMS)
    )
    confidence = min(0.95, 0.45 + (0.12 * len(set(matched))))
    if intent == "unknown":
        confidence = 0.35

    return {
        "sentiment": sentiment,
        "intent": intent,
        "confidence": round(confidence, 2),
        "next_action": next_action,
        "signals": sorted(set(matched))[:6],
        "requires_human_review": intent in {"unknown", "objection", "not_interested"},
    }


def recommended_voice_flow() -> Dict[str, Any]:
    return {
        "enabled_by_default": False,
        "recommended_provider": VOICE_PROVIDER_DEFAULT,
        "position_in_workflow": "after reply classification or meaningful email engagement",
        "warm_lead_rules": [
            "Do not call raw Pipeline 2 volume leads.",
            "Use voice only after a reply, click, multiple opens, or a strong Pipeline 3 intent signal.",
            "Require a phone number, timezone check, DNC/opt-out check, and human approval before dialing.",
        ],
        "stages": [
            {"key": "qualification_gate", "label": "Confirm warm signal, score threshold, phone, timezone, and opt-out safety."},
            {"key": "pre_call_brief", "label": "Summarize ICP fit, latest signal, likely pain, and a short objective for the call."},
            {"key": "human_approval", "label": "Show the call brief and require approval before initiating any outbound call."},
            {"key": "ai_assisted_call", "label": "Use Twilio voice with an OpenAI realtime voice agent for the live conversation."},
            {"key": "guardrails", "label": "Identify the caller, honor opt-out immediately, avoid sensitive claims, and stop on low confidence."},
            {"key": "post_call_summary", "label": "Transcribe, classify disposition, extract objections, and update lead score."},
            {"key": "meeting_or_follow_up", "label": "Book a meeting when requested, otherwise enqueue the correct follow-up."},
            {"key": "crm_learning", "label": "Sync outcome to CRM and feed results into the learning loop."},
        ],
        "environment_variables": [
            "VOICE_ASSISTANT_ENABLED",
            "VOICE_PROVIDER",
            "VOICE_MIN_REVENUE_SCORE",
            "TWILIO_ACCOUNT_SID",
            "TWILIO_AUTH_TOKEN",
            "TWILIO_FROM_NUMBER",
            "OPENAI_API_KEY",
        ],
    }


def refresh_workflow_summary(workflow: Dict[str, Any]) -> Dict[str, Any]:
    leads = workflow.get("leads", [])
    scores = [_as_number(lead.get("revenue_score")) for lead in leads if _as_number(lead.get("revenue_score")) > 0]
    action_breakdown = _count_by(leads, "next_best_action")
    email_breakdown = _count_by(leads, "email_status")
    voice_breakdown = _count_by(leads, "voice_status")
    meeting_breakdown = _count_by(leads, "meeting_status")
    crm_breakdown = _count_by(leads, "crm_status")
    sent = email_breakdown.get("sent", 0) + email_breakdown.get("engaged", 0) + email_breakdown.get("replied", 0)
    opens = sum(int(lead.get("opens") or 0) for lead in leads)
    clicks = sum(int(lead.get("clicks") or 0) for lead in leads)
    replies = sum(int(lead.get("replies") or 0) for lead in leads)

    workflow["summary"] = {
        "total_leads": len(leads),
        "duplicates_removed": workflow.get("source", {}).get("duplicates_removed", 0),
        "with_email": sum(1 for lead in leads if _present(lead.get("email"))),
        "average_revenue_score": round(mean(scores), 1) if scores else 0,
        "hot_or_high": sum(1 for lead in leads if str(lead.get("revenue_tier")).lower() in {"hot", "high"}),
        "next_best_action_breakdown": action_breakdown,
        "email_status_breakdown": email_breakdown,
        "voice_status_breakdown": voice_breakdown,
        "meeting_status_breakdown": meeting_breakdown,
        "crm_status_breakdown": crm_breakdown,
        "engagement": {
            "sent": sent,
            "opens": opens,
            "clicks": clicks,
            "replies": replies,
            "open_rate_pct": round(opens / sent * 100, 1) if sent else 0,
            "reply_rate_pct": round(replies / sent * 100, 1) if sent else 0,
        },
        "learning_loop": build_learning_insights(leads),
    }
    workflow["stages"] = _build_stages(workflow)
    return workflow


def build_learning_insights(leads: List[Dict[str, Any]]) -> Dict[str, Any]:
    total = len(leads)
    if not total:
        return {"insights": [], "recommendations": []}
    replies = [lead for lead in leads if int(lead.get("replies") or 0) > 0]
    engaged = [lead for lead in leads if int(lead.get("opens") or 0) > 0 or int(lead.get("clicks") or 0) > 0]
    meetings = [lead for lead in leads if lead.get("meeting_status") == "booked"]
    insights = [
        f"{len(engaged)} of {total} leads have engagement.",
        f"{len(replies)} replies captured for classification.",
        f"{len(meetings)} meetings booked from this workflow.",
    ]
    recommendations = []
    if total and len(engaged) / total < 0.2:
        recommendations.append("Test a tighter subject line and stronger first-line personalization.")
    if replies and not meetings:
        recommendations.append("Prioritize reply handling and meeting CTA clarity.")
    if not replies and engaged:
        recommendations.append("Send a short value-add follow-up to engaged leads before using voice.")
    if not recommendations:
        recommendations.append("Keep the current ICP and sequence pattern; monitor reply quality before scaling.")
    return {"insights": insights, "recommendations": recommendations}


def dedupe_leads(leads: Iterable[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    seen = set()
    unique = []
    duplicates = 0
    for lead in leads:
        key = lead_key(lead)
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        unique.append(lead)
    return unique, duplicates


def lead_key(lead: Dict[str, Any]) -> str:
    email = _clean_email(lead.get("email"))
    if email:
        return f"email:{email}"
    linkedin = _clean_text(lead.get("linkedin_url")).lower()
    if linkedin:
        return f"linkedin:{linkedin.rstrip('/')}"
    name = _clean_text(lead.get("name") or lead.get("contact_name")).lower()
    company = _company_name(lead).lower()
    return f"name_company:{name}|{company}" if name or company else f"anon:{uuid.uuid4().hex}"


def _normalize_options(options: Dict[str, Any]) -> Dict[str, Any]:
    require_approval = bool(options.get("require_approval", True))
    auto_send = bool(options.get("auto_send_email", False)) and not require_approval
    return {
        "generate_email": bool(options.get("generate_email", True)),
        "require_approval": require_approval,
        "auto_send_email": auto_send,
        "enable_voice_assistant": bool(options.get("enable_voice_assistant", False)),
        "voice_provider": options.get("voice_provider") or os.getenv("VOICE_PROVIDER", VOICE_PROVIDER_DEFAULT),
        "voice_min_revenue_score": int(options.get("voice_min_revenue_score") or VOICE_MIN_SCORE_DEFAULT),
        "tracking_enabled": bool(options.get("tracking_enabled", True)),
        "public_base_url": str(options.get("public_base_url") or "").rstrip("/"),
    }


def _build_lead_state(lead: Dict[str, Any], pipeline_type: str, options: Dict[str, Any]) -> Dict[str, Any]:
    score = _as_number(lead.get("revenue_score") or lead.get("intent_score") or lead.get("confidence_score") or lead.get("score"))
    state = {
        "lead_key": lead_key(lead),
        "name": _clean_text(lead.get("name") or lead.get("contact_name") or "Unknown"),
        "title": _clean_text(lead.get("title")),
        "company": _company_name(lead),
        "email": _clean_text(lead.get("email")),
        "linkedin_url": _clean_text(lead.get("linkedin_url")),
        "phone": _clean_text(lead.get("phone") or lead.get("phone_number")),
        "pipeline_source": lead.get("pipeline_source") or pipeline_type,
        "company_id": lead.get("company_id"),
        "company_profile": lead.get("company_profile") or {},
        "company_intelligence": lead.get("company_intelligence") or {},
        "revenue_score": score,
        "revenue_tier": lead.get("revenue_tier") or lead.get("tier") or "low",
        "buying_stage": lead.get("buying_stage") or "prospecting",
        "next_best_action": lead.get("next_best_action") or "review_lead",
        "revenue_signals": lead.get("revenue_signals") or [],
        "intent_level": lead.get("intent_level"),
        "evidence_url": lead.get("evidence_url") or lead.get("source_post") or "",
        "email_status": "ready_for_draft" if _present(lead.get("email")) else "needs_email",
        "draft_id": None,
        "opens": 0,
        "clicks": 0,
        "replies": 0,
        "reply_classification": None,
        "meeting_status": "not_started",
        "crm_status": "not_synced",
        "tracking": {
            "open_id": uuid.uuid4().hex,
            "click_id": uuid.uuid4().hex,
        },
        "voice_status": "disabled",
        "voice": {
            "provider": options["voice_provider"],
            "recommended_flow": "voice_assistant_for_warm_leads_only",
        },
    }
    _refresh_voice_status(state, {
        "enable_voice_assistant": options["enable_voice_assistant"],
        "voice_min_revenue_score": options["voice_min_revenue_score"],
        "voice_provider": options["voice_provider"],
    })
    return state


def _refresh_voice_status(lead: Dict[str, Any], config: Dict[str, Any]) -> None:
    if not config.get("enable_voice_assistant"):
        lead["voice_status"] = "disabled"
        return
    min_score = int(config.get("voice_min_revenue_score") or VOICE_MIN_SCORE_DEFAULT)
    if not _is_warm_for_voice(lead, min_score):
        lead["voice_status"] = "waiting_for_warm_signal"
    elif not _present(lead.get("phone")):
        lead["voice_status"] = "needs_phone_enrichment"
    else:
        lead["voice_status"] = "queued_for_human_approval"
    lead["voice"] = {
        **(lead.get("voice") or {}),
        "provider": config.get("voice_provider") or VOICE_PROVIDER_DEFAULT,
        "min_revenue_score": min_score,
        "guardrail": "Call only after warm signal, phone enrichment, DNC/timezone check, and human approval.",
    }


def _is_warm_for_voice(lead: Dict[str, Any], min_score: int) -> bool:
    score = _as_number(lead.get("revenue_score"))
    tier = str(lead.get("revenue_tier") or "").lower()
    stage = str(lead.get("buying_stage") or "").lower()
    action = str(lead.get("next_best_action") or "").lower()
    pipeline = str(lead.get("pipeline_source") or "").lower()
    engagement = (
        int(lead.get("replies") or 0) > 0
        or int(lead.get("clicks") or 0) > 0
        or int(lead.get("opens") or 0) >= 2
    )
    strong_intent_source = (
        "pipeline3" in pipeline
        and score >= min_score
        and (tier in {"hot", "high"} or stage in {"evaluation", "active_research", "problem_aware"})
    )
    return bool(
        engagement
        or strong_intent_source
        or (score >= max(min_score + 8, 80) and action == "send_personalized_outreach")
    )


def _build_stages(workflow: Dict[str, Any]) -> List[Dict[str, Any]]:
    summary = workflow.get("summary", {})
    config = workflow.get("config", {})
    leads = workflow.get("leads", [])
    email_status = summary.get("email_status_breakdown", {})
    voice_status = summary.get("voice_status_breakdown", {})
    engagement = summary.get("engagement", {})
    drafts_ready = email_status.get("draft_ready", 0)
    sent = engagement.get("sent", 0)
    replies = engagement.get("replies", 0)
    meetings = summary.get("meeting_status_breakdown", {}).get("booked", 0)
    crm_synced = summary.get("crm_status_breakdown", {}).get("synced", 0)

    stage_data = {
        "generate_leads": ("completed", f"{workflow.get('source', {}).get('input_leads', len(leads))} source leads"),
        "dedupe_score": ("completed", f"{len(leads)} unique leads, {summary.get('duplicates_removed', 0)} duplicates removed"),
        "next_best_action": ("completed", f"{len(summary.get('next_best_action_breakdown', {}))} action types"),
        "personalized_email": (
            "completed" if drafts_ready or sent else ("pending" if config.get("generate_email") else "skipped"),
            f"{drafts_ready + sent} drafts ready/sent",
        ),
        "approval_send": (
            "active" if drafts_ready and config.get("require_approval", True) else ("completed" if sent else "pending"),
            "human approval required" if config.get("require_approval", True) else "auto-send enabled",
        ),
        "track_engagement": (
            "active" if drafts_ready or sent else "pending",
            f"{engagement.get('opens', 0)} opens, {engagement.get('clicks', 0)} clicks, {replies} replies",
        ),
        "reply_classification": (
            "completed" if replies else "ready",
            f"{replies} replies classified",
        ),
        "voice_assistant": (
            "disabled" if not config.get("enable_voice_assistant") else ("active" if any(v for k, v in voice_status.items() if k != "disabled") else "waiting"),
            _voice_stage_detail(voice_status),
        ),
        "meeting_booking": (
            "completed" if meetings else "pending",
            f"{meetings} meetings booked",
        ),
        "crm_update": (
            "completed" if crm_synced else "pending",
            f"{crm_synced} leads synced",
        ),
        "learning_loop": (
            "active",
            "feedback ready" if leads else "waiting for leads",
        ),
    }

    return [
        {"key": key, "label": label, "status": stage_data[key][0], "detail": stage_data[key][1]}
        for key, label in STAGE_ORDER
    ]


def _voice_stage_detail(voice_status: Dict[str, int]) -> str:
    if not voice_status or voice_status.get("disabled"):
        return "voice disabled"
    parts = []
    for key in ("queued_for_human_approval", "needs_phone_enrichment", "waiting_for_warm_signal"):
        if voice_status.get(key):
            parts.append(f"{voice_status[key]} {key.replace('_', ' ')}")
    return ", ".join(parts) if parts else "no voice candidates yet"


def _workflow_status_from_leads(leads: List[Dict[str, Any]], config: Dict[str, Any]) -> str:
    if any(lead.get("meeting_status") == "booked" for lead in leads):
        return "meeting_booked"
    if any(int(lead.get("replies") or 0) > 0 for lead in leads):
        return "reply_handling"
    if any(int(lead.get("opens") or 0) > 0 or int(lead.get("clicks") or 0) > 0 for lead in leads):
        return "engagement_tracking"
    if any(lead.get("email_status") == "sent" for lead in leads):
        return "email_sent"
    if any(lead.get("email_status") == "draft_ready" for lead in leads):
        return "awaiting_email_approval" if config.get("require_approval", True) else "email_ready_to_send"
    return "ready"


def _tracking_payload(lead: Dict[str, Any], public_base_url: str) -> Dict[str, Any]:
    tracking = lead.get("tracking") or {}
    public_base_url = str(public_base_url or "").rstrip("/")
    if not public_base_url:
        return tracking
    tracking["open_url"] = f"{public_base_url}/api/outreach/track/open/{tracking.get('open_id')}.gif"
    tracking["click_base_url"] = f"{public_base_url}/api/outreach/track/click/{tracking.get('click_id')}"
    tracking["pixel_html"] = f'<img src="{tracking["open_url"]}" width="1" height="1" alt="" style="display:none" />'
    return tracking


def _find_lead(
    workflow: Dict[str, Any],
    *,
    lead_key: Optional[str] = None,
    draft_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    for lead in workflow.get("leads", []):
        if lead_key and lead.get("lead_key") == lead_key:
            return lead
        if draft_id and lead.get("draft_id") == draft_id:
            return lead
    return None


def _add_event_to_db(
    workflow_id: str,
    lead_key: Optional[str],
    event_type: str,
    metadata: Dict[str, Any],
    db_path: str = DEFAULT_DB_PATH,
) -> None:
    init_autonomous_workflow_db(db_path)
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO autonomous_events (id, workflow_id, lead_key, event_type, metadata, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            f"evt_{uuid.uuid4().hex[:16]}",
            workflow_id,
            lead_key,
            event_type,
            json.dumps(metadata or {}),
            utc_now(),
        ),
    )
    conn.commit()
    conn.close()


def _row_to_workflow(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "version": WORKFLOW_VERSION,
        "user_id": row["user_id"],
        "job_id": row["job_id"],
        "status": row["status"],
        "draft_file_id": row["draft_file_id"],
        "voice_enabled": bool(row["voice_enabled"]),
        "auto_send_enabled": bool(row["auto_send_enabled"]),
        "config": _json_load(row["config"], {}),
        "summary": _json_load(row["summary"], {}),
        "stages": _json_load(row["stages"], []),
        "leads": _json_load(row["leads"], []),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _json_load(raw: Any, fallback: Any) -> Any:
    try:
        return json.loads(raw) if raw else fallback
    except Exception:
        return fallback


def _company_name(lead: Dict[str, Any]) -> str:
    company = lead.get("company") or lead.get("company_name")
    if isinstance(company, dict):
        company = company.get("name") or company.get("company_name")
    return _clean_text(company)


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if text.upper() == "N/A":
        return ""
    return re.sub(r"\s+", " ", text)


def _clean_email(value: Any) -> str:
    text = _clean_text(value).lower()
    return text if "@" in text else ""


def _present(value: Any) -> bool:
    return bool(_clean_text(value))


def _as_number(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    if 0 < number <= 1:
        number *= 100
    return round(number, 1)


def _count_by(items: Iterable[Dict[str, Any]], key: str) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for item in items:
        value = str(item.get(key) or "unknown")
        counts[value] = counts.get(value, 0) + 1
    return counts
