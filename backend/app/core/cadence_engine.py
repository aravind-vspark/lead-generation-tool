"""
Cadence Automation Engine — Senior Sales Head & BDM Architecture

Provides end-to-end sales automation:
1. Lead Prioritization: Classifies leads as 🔥 HOT, ☀️ WARM, or ❄️ COLD.
2. Per-Lead Draft Generation: Generates role-based outreach tailored to Economic Buyers,
   Operational Leads, and Technical Evaluators.
3. Automated 24-48h Follow-Up Cadence: Automatically sends follow-up emails if no reply
   is received within 24-48 hours.
4. AI Voice Agent Escalation: If no reply after follow-up, prepares an executive pre-call
   brief and triggers automated voice calls to arrange a meeting.
5. Closed-Loop Conversion: Automatically stops outreach upon reply or meeting booking,
   syncs to CRM, and updates lead lifecycle status.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from backend.app.core.db_paths import USERS_DB_PATH

logger = logging.getLogger(__name__)

DEFAULT_DB_PATH = os.getenv("CADENCE_DB_PATH", USERS_DB_PATH)


# ── Database Initialization ──────────────────────────────────────────────

def init_cadence_db(db_path: str = DEFAULT_DB_PATH) -> None:
    """Initialize cadence tracking tables in users.db."""
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS cadence_leads (
            id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            lead_key TEXT UNIQUE,
            name TEXT NOT NULL,
            title TEXT,
            company TEXT,
            email TEXT,
            phone TEXT,
            linkedin_url TEXT,
            lead_temperature TEXT DEFAULT 'warm',
            buying_committee_role TEXT DEFAULT 'operational_evaluator',
            deliverability_tier TEXT DEFAULT 'silver',
            revenue_score REAL DEFAULT 0,
            icp_topic TEXT,
            pitch_angle TEXT,
            cadence_step INTEGER DEFAULT 1,
            status TEXT DEFAULT 'active',
            enable_followup INTEGER DEFAULT 1,
            enable_voice INTEGER DEFAULT 1,
            followup_delay_hours INTEGER DEFAULT 36,
            voice_delay_hours INTEGER DEFAULT 36,
            initial_subject TEXT,
            initial_body TEXT,
            initial_sent_at TIMESTAMP,
            followup_due_at TIMESTAMP,
            followup_subject TEXT,
            followup_body TEXT,
            followup_sent_at TIMESTAMP,
            voice_due_at TIMESTAMP,
            voice_called_at TIMESTAMP,
            voice_outcome TEXT,
            voice_brief TEXT,
            reply_received INTEGER DEFAULT 0,
            reply_body TEXT,
            reply_intent TEXT,
            meeting_booked INTEGER DEFAULT 0,
            meeting_time TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    """)
    
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_cadence_user ON cadence_leads(user_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_cadence_status ON cadence_leads(status)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_cadence_email ON cadence_leads(email)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_cadence_followup ON cadence_leads(cadence_step, followup_due_at)")
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS cadence_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cadence_id TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            action_type TEXT NOT NULL,
            details TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (cadence_id) REFERENCES cadence_leads (id)
        )
    """)
    
    conn.commit()
    conn.close()


# ── Lead Temperature Prioritization ──────────────────────────────────────

def classify_lead_temperature(lead: Dict[str, Any]) -> str:
    """
    Classify lead temperature as 'hot', 'warm', or 'cold' from a Senior Sales Head perspective.
    
    Criteria:
      🔥 HOT: High Revenue Readiness (>= 70) OR (>= 60 + Economic Buyer / C-Level) OR verified buying pain.
      ☀️ WARM: Score between 45 and 69, or Operational/Technical evaluator with valid corporate email.
      ❄️ COLD: Score < 45 or early account discovery with no direct intent signal.
    """
    raw_score = lead.get("revenue_score") or lead.get("confidence_score") or lead.get("intent_score") or 0
    try:
        score = float(raw_score)
        if score > 0 and score <= 1.0:
            score = score * 100
    except (ValueError, TypeError):
        score = 0

    role = str(lead.get("buying_committee_role") or "").lower()
    title = str(lead.get("title") or "").lower()
    signals = lead.get("signals_found") or lead.get("revenue_signals") or []
    has_buyer_signal = any("buyer:" in str(s).lower() or "challenge" in str(s).lower() for s in signals)
    deliv = str(lead.get("deliverability_tier") or "").lower()

    # Economic buyer keywords
    is_exec = role == "economic_buyer" or any(t in title for t in ["ceo", "founder", "president", "vp", "director", "head of", "c-level"])

    if score >= 70 or (score >= 58 and is_exec and "platinum" in deliv) or has_buyer_signal:
        return "hot"
    elif score >= 45 or "platinum" in deliv or "gold" in deliv:
        return "warm"
    else:
        return "cold"


# ── Personalized Outreach Drafting ───────────────────────────────────────

def generate_personalized_draft(
    lead: Dict[str, Any],
    pitch_type: str = "auto",
    custom_instructions: str = "",
    sender_name: str = "Sales Team",
    sender_company: str = "Our Team",
    engagement_model: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Generate role-aligned, high-converting outreach email copy.
    
    Adapts pitch angle dynamically:
      • Economic Buyer: High-level ROI, cost reduction, EBITDA / revenue expansion.
      • Operational Evaluator: Day-to-day efficiency, bottleneck reduction, team throughput.
      • Technical Evaluator: Architecture, security, seamless API/system integration.
      • Follow-Up 1: Courteous 24-48h bump offering a 10-minute discovery call.
    """
    name = (lead.get("name") or "there").split()[0].capitalize()
    title = lead.get("title") or "Leader"
    company = lead.get("company") or lead.get("company_name") or "your team"
    role = str(lead.get("buying_committee_role") or "").lower()
    topic = lead.get("icp_topic") or lead.get("topic") or "AI automation & operational efficiency"
    temp = classify_lead_temperature(lead)
    raw_pitch_angle = str(lead.get("persona_pitch_angle") or lead.get("committee_pitch_angle") or "").strip()
    model = (engagement_model or lead.get("engagement_model") or "custom_engineering").lower().strip()

    # Sanitize pitch angle: never allow internal debug slugs, snake_case flags, or raw strings into executive outreach
    invalid_slugs = {
        "verified_signal_executive", "verified_executive", "verified_signal", 
        "assisted_review", "send_ready", "economic_buyer", "operational_evaluator", "technical_evaluator"
    }
    if not raw_pitch_angle or raw_pitch_angle.lower() in invalid_slugs or "_" in raw_pitch_angle:
        pitch_angle = ""
    else:
        pitch_angle = raw_pitch_angle

    if pitch_type == "auto":
        if "economic" in role:
            pitch_type = "economic_buyer"
        elif "technical" in role:
            pitch_type = "technical_evaluator"
        else:
            pitch_type = "operational_evaluator"

    if pitch_type == "follow_up":
        subject = f"Quick follow-up regarding {company} & {topic}"
        body = (
            f"Hi {name},\n\n"
            f"I wanted to quickly follow up on my note from yesterday regarding how teams like {company} "
            f"are approaching {topic}.\n\n"
            f"I know how busy your schedule can get. If improving your team's workflow and performance is on "
            f"your radar this quarter, would you be open to a brief 10-minute introductory chat this Thursday or Friday?\n\n"
            f"Best regards,\n"
            f"{sender_name}\n"
            f"{sender_company}"
        )
    elif pitch_type == "economic_buyer":
        if model == "custom_engineering":
            subject = f"Custom {topic} engineering for {company}"
            angle_sentence = (
                f"{pitch_angle}"
                if pitch_angle
                else f"Rather than forcing rigid off-the-shelf software or waiting months to hire in-house, our engineering team builds and deploys custom {topic} solutions tailored to {company}'s exact stack on milestone delivery."
            )
            body = (
                f"Hi {name},\n\n"
                f"Given your leadership as {title} at {company}, I am reaching out because leadership in your space "
                f"is prioritizing custom efficiency and measurable ROI around {topic}.\n\n"
                f"{angle_sentence}\n\n"
                f"Do you have 15 minutes next week for a brief briefing on how we could engineer similar bottom-line gains for {company}?\n\n"
                f"Best regards,\n"
                f"{sender_name}\n"
                f"{sender_company}"
            )
        elif model == "staff_augmentation":
            subject = f"Dedicated engineering squad for {company}'s {topic} roadmap"
            angle_sentence = (
                f"{pitch_angle}"
                if pitch_angle
                else f"Internal developer bandwidth is usually the biggest bottleneck to shipping your {topic} roadmap. We provide senior, vetted engineering squads ready to plug into your stack within days."
            )
            body = (
                f"Hi {name},\n\n"
                f"Given your leadership driving technical roadmap execution as {title} at {company}, "
                f"we partner with engineering leaders to clear sprint backlogs around {topic}.\n\n"
                f"{angle_sentence}\n\n"
                f"Could we share a 10-minute overview of our squad capabilities and past milestone projects?\n\n"
                f"Best regards,\n"
                f"{sender_name}\n"
                f"{sender_company}"
            )
        else:
            subject = f"Accelerating {topic} outcomes for {company}"
            angle_sentence = (
                f"Specifically around {pitch_angle.lower()}, our partners typically see 30-40% operational efficiency gains within the first 60 days."
                if pitch_angle
                else f"We help companies like {company} streamline critical processes, eliminate pipeline bottlenecks, and scale revenue without adding headcount."
            )
            body = (
                f"Hi {name},\n\n"
                f"Given your leadership as {title} at {company}, I am reaching out because executive leaders in your space "
                f"are prioritizing measurable ROI and reduced operational overhead around {topic}.\n\n"
                f"{angle_sentence}\n\n"
                f"Do you have 15 minutes next week for a high-level briefing on how we could drive similar bottom-line gains for {company}?\n\n"
                f"Best regards,\n"
                f"{sender_name}\n"
                f"{sender_company}"
            )
    elif pitch_type == "technical_evaluator":
        subject = f"Architecture & integration for {company}'s {topic}"
        angle_sentence = (
            f"Specifically regarding {pitch_angle.lower()}, our architecture ensures zero data loss and automated reconciliation."
            if pitch_angle
            else f"Our platform was built engineered-first to easily plug into modern data and workflow stacks."
        )
        body = (
            f"Hi {name},\n\n"
            f"As {title} overseeing technical systems at {company}, you likely focus on reliability, "
            f"data integrity, and frictionless stack integration.\n\n"
            f"{angle_sentence}\n\n"
            f"Could we share a 10-minute technical overview and documentation to see if it aligns with your architectural roadmap?\n\n"
            f"Best regards,\n"
            f"{sender_name}\n"
            f"{sender_company}"
        )
    else:  # operational_evaluator
        subject = f"Streamlining {topic} bottlenecks at {company}"
        angle_sentence = (
            f"Specifically regarding {pitch_angle.lower()}, our workflow automations eliminate repetitive delays across operational handoffs."
            if pitch_angle
            else f"We provide an automated workflow platform that eliminates repetitive bottlenecks and boosts daily throughput."
        )
        body = (
            f"Hi {name},\n\n"
            f"I noticed your role driving operations as {title} at {company}. Many operational leaders we partner with "
            f"are dealing with manual overhead and visibility gaps around {topic}.\n\n"
            f"{angle_sentence}\n\n"
            f"Would you be open to seeing a 2-minute workflow walkthrough to see how this could save your team hours each week?\n\n"
            f"Best regards,\n"
            f"{sender_name}\n"
            f"{sender_company}"
        )

    return {
        "lead_name": lead.get("name"),
        "lead_email": lead.get("email"),
        "lead_company": company,
        "lead_temperature": temp,
        "buying_committee_role": role or "operational_evaluator",
        "pitch_type": pitch_type,
        "subject": subject,
        "body": body,
        "suggested_followup_hours": 36,
    }


# ── Enrollment & Sending ─────────────────────────────────────────────────

def enroll_lead_in_cadence(
    user_id: int,
    lead: Dict[str, Any],
    subject: str,
    body: str,
    enable_followup: bool = True,
    enable_voice: bool = True,
    followup_delay_hours: int = 36,
    db_path: str = DEFAULT_DB_PATH,
) -> Dict[str, Any]:
    """
    Save initial email and enroll lead in the automated 24-48h cadence.
    Calculates followup_due_at and voice_due_at timestamps.
    """
    init_cadence_db(db_path)
    cadence_id = f"cad_{uuid.uuid4().hex[:12]}"
    now = datetime.utcnow()
    followup_due = now + timedelta(hours=max(0, followup_delay_hours))
    voice_due = followup_due + timedelta(hours=36)
    
    email = lead.get("email", "").strip()
    name = lead.get("name", "Unknown").strip()
    company = (lead.get("company") or lead.get("company_name") or "Unknown").strip()
    lead_key = f"{email.lower()}|{company.lower()}" if email else f"{name.lower()}|{company.lower()}"
    temp = classify_lead_temperature(lead)
    
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    cursor.execute("""
        INSERT INTO cadence_leads (
            id, user_id, lead_key, name, title, company, email, phone, linkedin_url,
            lead_temperature, buying_committee_role, deliverability_tier, revenue_score,
            icp_topic, pitch_angle, cadence_step, status, enable_followup, enable_voice,
            followup_delay_hours, initial_subject, initial_body, initial_sent_at,
            followup_due_at, voice_due_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(lead_key) DO UPDATE SET
            cadence_step = 1,
            status = 'active',
            initial_subject = excluded.initial_subject,
            initial_body = excluded.initial_body,
            initial_sent_at = excluded.initial_sent_at,
            followup_due_at = excluded.followup_due_at,
            voice_due_at = excluded.voice_due_at,
            reply_received = 0,
            meeting_booked = 0,
            updated_at = CURRENT_TIMESTAMP
    """, (
        cadence_id, user_id, lead_key, name, lead.get("title", ""), company,
        email, lead.get("phone", ""), lead.get("linkedin_url", ""),
        temp, lead.get("buying_committee_role", "operational_evaluator"),
        lead.get("deliverability_tier", "silver"),
        float(lead.get("revenue_score") or lead.get("intent_score") or 0),
        lead.get("icp_topic") or lead.get("topic", ""),
        lead.get("persona_pitch_angle") or lead.get("committee_pitch_angle", ""),
        1, "active", 1 if enable_followup else 0, 1 if enable_voice else 0,
        followup_delay_hours, subject, body, now.isoformat(),
        followup_due.isoformat(), voice_due.isoformat()
    ))
    
    cursor.execute("""
        INSERT INTO cadence_logs (cadence_id, user_id, action_type, details)
        VALUES (?, ?, 'initial_email_enrolled', ?)
    """, (cadence_id, user_id, json.dumps({"subject": subject, "to": email})))
    
    conn.commit()
    conn.close()
    
    return {
        "cadence_id": cadence_id,
        "lead_name": name,
        "lead_email": email,
        "lead_temperature": temp,
        "status": "active",
        "cadence_step": 1,
        "followup_due_at": followup_due.isoformat(),
        "voice_due_at": voice_due.isoformat(),
    }


# ── Cadence Processor: 24-48h Follow-up & Voice Escalation ───────────────

def process_automated_cadence(
    user_id: Optional[int] = None,
    send_email_func: Optional[Any] = None,
    db_path: str = DEFAULT_DB_PATH,
) -> Dict[str, Any]:
    """
    Automated cadence runner:
    1. Finds leads sent 24-48h ago with no reply -> triggers Follow-Up Email 1.
    2. Finds leads where follow-up was sent 24-48h ago with still no reply -> escalates to AI Voice Agent.
    """
    init_cadence_db(db_path)
    now = datetime.utcnow()
    now_iso = now.isoformat()
    
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    user_filter = "AND user_id = ?" if user_id is not None else ""
    params = [user_id] if user_id is not None else []
    
    # ── 1. Due Follow-ups (Step 1 -> Step 2) ───────────────────────────────
    cursor.execute(f"""
        SELECT * FROM cadence_leads
        WHERE status = 'active'
          AND cadence_step = 1
          AND enable_followup = 1
          AND reply_received = 0
          AND meeting_booked = 0
          AND followup_due_at <= ?
          {user_filter}
        LIMIT 50
    """, [now_iso] + params)
    
    due_followups = [dict(row) for row in cursor.fetchall()]
    followups_sent = 0
    
    for row in due_followups:
        lead_dict = {
            "name": row["name"],
            "title": row["title"],
            "company": row["company"],
            "email": row["email"],
            "buying_committee_role": row["buying_committee_role"],
            "icp_topic": row["icp_topic"],
            "persona_pitch_angle": row["pitch_angle"],
        }
        draft = generate_personalized_draft(lead_dict, pitch_type="follow_up")
        
        # Execute email send if sender callback provided
        send_success = True
        if send_email_func and callable(send_email_func):
            try:
                send_email_func(
                    to_email=row["email"],
                    subject=draft["subject"],
                    body=draft["body"],
                    user_id=row["user_id"]
                )
            except Exception as exc:
                logger.warning("Cadence automated follow-up send failed for %s: %s", row["email"], exc)
                send_success = False

        if send_success:
            voice_due = now + timedelta(hours=row["voice_delay_hours"] or 36)
            cursor.execute("""
                UPDATE cadence_leads
                SET cadence_step = 2,
                    followup_subject = ?,
                    followup_body = ?,
                    followup_sent_at = ?,
                    voice_due_at = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (draft["subject"], draft["body"], now_iso, voice_due.isoformat(), row["id"]))
            
            cursor.execute("""
                INSERT INTO cadence_logs (cadence_id, user_id, action_type, details)
                VALUES (?, ?, 'followup_email_sent', ?)
            """, (row["id"], row["user_id"], json.dumps({"subject": draft["subject"], "to": row["email"]})))
            
            followups_sent += 1
            
    # ── 2. Due Voice Escalations (Step 2 -> Step 3) ───────────────────────
    cursor.execute(f"""
        SELECT * FROM cadence_leads
        WHERE status = 'active'
          AND cadence_step = 2
          AND enable_voice = 1
          AND reply_received = 0
          AND meeting_booked = 0
          AND voice_due_at <= ?
          {user_filter}
        LIMIT 25
    """, [now_iso] + params)
    
    due_voice = [dict(row) for row in cursor.fetchall()]
    voice_queued = 0
    
    for row in due_voice:
        # Generate Pre-Call Executive Brief
        brief = (
            f"AI Voice Agent Brief:\n"
            f"Prospect: {row['name']} ({row['title']} @ {row['company']})\n"
            f"Phone: {row['phone'] or 'Needs phone enrichment'}\n"
            f"Lead Temperature: {row['lead_temperature'].upper()}\n"
            f"History: Initial email sent {row['initial_sent_at'][:10]}, follow-up sent {row['followup_sent_at'][:10] or 'N/A'}. No reply received.\n"
            f"Objective: Secure a 15-minute product overview call with the Account Executive.\n"
            f"Conversation Hook: 'Hi {row['name'].split()[0]}, I noticed your work on {row['icp_topic']} at {row['company']}. I sent a couple notes this week and wanted to quickly confirm if exploring this is on your radar.'"
        )
        
        cursor.execute("""
            UPDATE cadence_leads
            SET cadence_step = 3,
                voice_brief = ?,
                voice_called_at = ?,
                voice_outcome = 'queued_for_voice_call',
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (brief, now_iso, row["id"]))
        
        cursor.execute("""
            INSERT INTO cadence_logs (cadence_id, user_id, action_type, details)
            VALUES (?, ?, 'voice_call_escalated', ?)
        """, (row["id"], row["user_id"], json.dumps({"phone": row["phone"], "brief": brief})))
        
        voice_queued += 1

    conn.commit()
    conn.close()
    
    return {
        "status": "success",
        "evaluated_at": now_iso,
        "followups_due": len(due_followups),
        "followups_sent": followups_sent,
        "voice_escalations_due": len(due_voice),
        "voice_calls_queued": voice_queued,
    }


# ── Meeting Booking & Lifecycle Conversion ───────────────────────────────

def record_lead_conversion(
    lead_email: str,
    outcome: str = "meeting_booked",
    meeting_time: str = "",
    notes: str = "",
    user_id: Optional[int] = None,
    db_path: str = DEFAULT_DB_PATH,
) -> Dict[str, Any]:
    """
    Halts all future cadence emails and calls once lead agrees to meet or converts!
    Enforces user_id ownership and writes opt_out emails into the suppression list.
    """
    init_cadence_db(db_path)
    clean_email = (lead_email or "").strip().lower()
    now_iso = datetime.utcnow().isoformat()
    
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    is_meeting = outcome in {"meeting_booked", "interested", "won"}
    new_status = "converted" if is_meeting else ("opted_out" if outcome == "opt_out" else "paused")

    if user_id is not None:
        cursor.execute("""
            UPDATE cadence_leads
            SET status = ?,
                meeting_booked = ?,
                meeting_time = ?,
                cadence_step = 4,
                updated_at = CURRENT_TIMESTAMP
            WHERE LOWER(email) = ? AND user_id = ?
        """, (new_status, 1 if is_meeting else 0, meeting_time, clean_email, int(user_id)))
    else:
        cursor.execute("""
            UPDATE cadence_leads
            SET status = ?,
                meeting_booked = ?,
                meeting_time = ?,
                cadence_step = 4,
                updated_at = CURRENT_TIMESTAMP
            WHERE LOWER(email) = ?
        """, (new_status, 1 if is_meeting else 0, meeting_time, clean_email))
    
    updated_count = cursor.rowcount
    conn.commit()
    conn.close()

    if outcome == "opt_out" and clean_email:
        try:
            from backend.app.core.governance import add_suppression
            add_suppression(email=clean_email, user_id=user_id, reason="opt_out", source="cadence_conversion", db_path=db_path)
        except Exception as exc:
            logger.warning(f"Could not sync cadence opt_out to suppression list: {exc}")
    
    return {
        "email": clean_email,
        "status": new_status,
        "meeting_booked": is_meeting,
        "updated_count": updated_count,
        "message": f"Lead cadence successfully updated to {new_status}."
    }


def list_cadence_leads(
    user_id: int,
    temperature: Optional[str] = None,
    step: Optional[int] = None,
    limit: int = 50,
    db_path: str = DEFAULT_DB_PATH,
) -> List[Dict[str, Any]]:
    """List enrolled cadence leads with filters for Sales Heads & BDMs."""
    init_cadence_db(db_path)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    conditions = ["user_id = ?"]
    params: List[Any] = [user_id]
    
    if temperature:
        conditions.append("lead_temperature = ?")
        params.append(temperature.lower())
    if step:
        conditions.append("cadence_step = ?")
        params.append(int(step))
        
    query = f"""
        SELECT * FROM cadence_leads
        WHERE {' AND '.join(conditions)}
        ORDER BY updated_at DESC
        LIMIT ?
    """
    params.append(limit)
    cursor.execute(query, params)
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows
