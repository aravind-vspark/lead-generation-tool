"""
Email Outreach — Draft → Review → Send (All Pipelines)
Generates personalised cold-outreach emails for enriched leads from
Pipeline 1 (Verified), Pipeline 2 (Volume), or Pipeline 3 (Intent).
Emails are DRAFTED first (not sent automatically) so the user can
preview, edit, and explicitly click Send for each one.

Architecture:
  • Pipeline runners or API calls `draft_emails()` → stores drafts in JSON.
  • FastAPI endpoints expose GET /drafts, PUT /drafts/:id, POST /drafts/:id/send.
  • Frontend renders each draft as an editable card with a Send button.
  • `normalize_lead()` maps different pipeline output formats to a common shape.
"""

import os
import json
import logging
import re
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional
from dataclasses import dataclass, field, asdict
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# ── Import core email infra ─────────────────────────────────────────────
from backend.app.core.email_providers import EmailSenderTool
from backend.app.core.email_validation import EmailValidator, EmailStatus

# ── LLM for email composition ───────────────────────────────────────────
from backend.app.core.llm_config import get_llm


# ── Constants ────────────────────────────────────────────────────────────
DRAFTS_DIR = Path(__file__).parent / "email_drafts"
DRAFTS_DIR.mkdir(exist_ok=True)


# ── Data classes ─────────────────────────────────────────────────────────

@dataclass
class EmailDraft:
    """A single draft email ready for review."""
    id: str                        # unique draft id
    lead_name: str
    lead_title: str
    lead_company: str
    to_email: str
    subject: str
    body: str
    score: float                   # confidence_score (P1/P2) or intent_score (P3)
    linkedin_url: str
    pipeline_source: str = ""      # pipeline1 | pipeline2 | pipeline3
    status: str = "draft"          # draft | sent | failed | invalid_email
    error: Optional[str] = None
    created_at: str = ""
    sent_at: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class DraftBatchResult:
    """Summary returned by the drafting step."""
    total: int = 0
    drafted: int = 0
    invalid_email: int = 0
    skipped_no_email: int = 0
    drafts_file: str = ""

    def summary_dict(self) -> Dict:
        return {
            "total": self.total,
            "drafted": self.drafted,
            "invalid_email": self.invalid_email,
            "skipped_no_email": self.skipped_no_email,
            "drafts_file": self.drafts_file,
        }


# ── Email content generator ─────────────────────────────────────────────

class OutreachEmailGenerator:
    """
    Uses an LLM to compose a short, personalised cold-outreach email.
    References the lead's name, title, company, ICP topic, and intent signal.
    """

    def __init__(self, sender_name: str = None, sender_company: str = None,
                 sender_value_prop: str = None):
        self.sender_name = self._clean_sender_name(
            sender_name or os.getenv("SENDER_NAME", "")
        )
        self.sender_company = self._clean_sender_company(
            sender_company or os.getenv("SENDER_COMPANY", os.getenv("COMPANY_NAME", ""))
        )
        self.sender_value_prop = sender_value_prop or os.getenv(
            "SENDER_VALUE_PROP",
            "helping companies generate high-quality leads using AI-powered tools",
        )
        try:
            self.llm = get_llm("groq", task="writing")
            self.llm_available = True
        except Exception:
            logger.warning("Groq LLM unavailable, falling back to OpenAI")
            try:
                self.llm = get_llm("openai", task="writing")
                self.llm_available = True
            except Exception as exc:
                logger.warning(f"Email LLM unavailable, using template fallback: {exc}")
                self.llm = None
                self.llm_available = False

    def generate(self, lead: Dict, icp_topic: str = "") -> Dict[str, str]:
        """Return {"subject": ..., "body": ...} for one lead."""
        name = lead.get("name", "there")
        title = lead.get("title", "")
        company = lead.get("company", "")
        intent = lead.get("intent_analysis", {})
        signals = intent.get("signals", []) or lead.get("signals_found", [])
        comment = lead.get("comment_text", "")
        industry = lead.get("industry", "")
        signal_type = lead.get("signal_type", "")  # Pipeline 1 buying signal
        tier = lead.get("tier", "")                 # Pipeline 1 tier
        company_context = lead.get("company_intelligence") or lead.get("company_profile") or {}
        company_description = company_context.get("description", "")
        business_model = company_context.get("business_model", "")
        technologies = company_context.get("technologies") or []
        classifications = company_context.get("classifications") or []
        company_signals = company_context.get("signals") or []

        signal_summary = ""
        if comment:
            signal_summary = (
                f'They recently engaged with a LinkedIn post, commenting: '
                f'"{comment[:200]}"'
            )
        elif signal_type:
            signal_summary = f"Buying signal detected: {signal_type}"
        elif signals:
            sig_list = signals if isinstance(signals, list) else [signals]
            signal_summary = f"Intent signals detected: {', '.join(str(s) for s in sig_list[:3])}"
        elif tier:
            signal_summary = f"Qualified as {tier} tier prospect"

        company_summary = self._company_summary(
            description=company_description,
            business_model=business_model,
            technologies=technologies,
            classifications=classifications,
            signals=company_signals,
        )

        prompt = self._build_prompt(
            name=name, title=title, company=company,
            industry=industry, icp_topic=icp_topic,
            signal_summary=signal_summary,
            company_summary=company_summary,
        )

        if not self.llm_available or self.llm is None:
            return self._fallback_email(name, title, company, icp_topic)

        try:
            response = self.llm.invoke(prompt)
            content = response.content if hasattr(response, "content") else str(response)
            email = self._parse_email_response(content, name, icp_topic)
            return self._repair_email(email, name, title, company, icp_topic)
        except Exception as exc:
            logger.error(f"LLM email generation failed: {exc}")
            self.llm_available = False
            return self._fallback_email(name, title, company, icp_topic)

    def _clean_sender_name(self, value: str) -> str:
        value = (value or "").strip()
        if not value:
            return ""
        if "@" in value:
            value = value.split("@", 1)[0]
        value = re.sub(r"\d+", " ", value)
        value = re.sub(r"[._\-]+", " ", value).strip()
        return " ".join(part.capitalize() for part in value.split())

    def _clean_sender_company(self, value: str) -> str:
        value = (value or "").strip()
        if value.lower() in {"our company", "company", "n/a", "none", "null"}:
            return ""
        if value.islower():
            return " ".join(part.capitalize() for part in value.split())
        return value

    def _signature(self) -> str:
        sender_name = self.sender_name or "Aravind"
        if self.sender_company:
            return f"Best,\n{sender_name}\n{self.sender_company}"
        return f"Best,\n{sender_name}"

    # ── internals ────────────────────────────────────────────────────────

    def _company_summary(self, *, description, business_model, technologies, classifications, signals) -> str:
        parts = []
        if description:
            parts.append(f"Company description: {str(description)[:240]}")
        if business_model:
            parts.append(f"Business model: {business_model}")
        if technologies:
            parts.append("Technologies: " + ", ".join(str(item) for item in technologies[:6]))
        if classifications:
            labels = []
            for item in classifications[:5]:
                if isinstance(item, dict):
                    label = item.get("label") or item.get("classification")
                    score = item.get("score")
                    labels.append(f"{label} {score}" if score is not None else str(label))
            if labels:
                parts.append("Company classifications: " + ", ".join(labels))
        if signals:
            signal_text = []
            for item in signals[:3]:
                if isinstance(item, dict):
                    signal_text.append(
                        f"{item.get('type')}: {str(item.get('description') or '')[:160]}"
                    )
            if signal_text:
                parts.append("Company signals: " + " | ".join(signal_text))
        return "\n".join(part for part in parts if part)

    def _build_prompt(self, *, name, title, company, industry, icp_topic,
                      signal_summary, company_summary="") -> str:
        title_line = f" ({title})" if title else ""
        company_line = f" at {company}" if company else ""
        industry_line = f" in the {industry} industry" if industry else ""
        sender_label = self.sender_name or "the sender"
        if self.sender_company:
            sender_label = f"{sender_label} from {self.sender_company}"
        signoff = self._signature()

        return f"""You are a world-class B2B cold-email copywriter.
Write a SHORT, personalised cold-outreach email (max 120 words body) for:

Recipient: {name}{title_line}{company_line}{industry_line}
{signal_summary}
{company_summary}

Sender: {sender_label}
Value proposition: {self.sender_value_prop}
Topic/solution: {icp_topic}

RULES:
- Subject line: max 8 words, curiosity-driven, NO spam words (free, guaranteed, act now).
- Opening line must reference one source-backed detail from the recipient, company context, or signal above. Never start with "I hope this email finds you well".
- Do not present inferred classifications as verified facts; phrase them naturally as context when useful.
- Body: 2-3 short paragraphs. Conversational, not salesy. End with a soft CTA (e.g. "Would a quick 15-min call next week make sense?").
- Do NOT include any placeholder brackets like [Your Name].
- Include a greeting and sign off exactly as:
{signoff}

Return ONLY the email in this exact format (no extra text):
SUBJECT: <subject line>
BODY:
<email body>"""

    def _parse_email_response(self, text: str, fallback_name: str,
                              icp_topic: str) -> Dict[str, str]:
        subject = ""
        body_lines: list = []
        in_body = False

        for line in text.strip().splitlines():
            stripped = line.strip()
            if stripped.upper().startswith("SUBJECT:"):
                subject = stripped[len("SUBJECT:"):].strip()
            elif stripped.upper().startswith("BODY:"):
                in_body = True
            elif in_body:
                body_lines.append(line)

        body = "\n".join(body_lines).strip()
        if not subject:
            subject = (f"Quick question about {icp_topic}"
                       if icp_topic else "Quick question")
        if not body:
            body = text.strip()
        return {"subject": subject, "body": body}

    def _repair_email(self, email: Dict[str, str], name, title, company, icp_topic):
        body = (email.get("body") or "").strip()
        if not body:
            return self._fallback_email(name, title, company, icp_topic)

        lines = [line.rstrip() for line in body.splitlines()]
        while lines and not lines[-1].strip():
            lines.pop()

        malformed_signature = False
        while lines:
            last = lines[-1].strip()
            last_lower = last.lower()
            if (
                "@" in last
                or last_lower in {"our company", "company"}
                or last_lower.endswith(", our company")
                or last_lower.endswith(", company")
            ):
                malformed_signature = True
                lines.pop()
                continue
            break

        body = "\n".join(lines).strip()
        first_name = str(name or "there").split()[0]
        if not re.match(r"^(hi|hello|hey)\b", body, flags=re.IGNORECASE):
            body = f"Hi {first_name},\n\n{body}"

        signature = self._signature()
        has_signoff = re.search(
            r"(^|\n)(best|thanks|regards|cheers),?\s*\n",
            body,
            flags=re.IGNORECASE,
        )
        if malformed_signature or not has_signoff:
            body = f"{body.rstrip()}\n\n{signature}"

        subject = (email.get("subject") or "").strip()
        if not subject:
            subject = f"Quick question about {icp_topic}" if icp_topic else "Quick question"
        return {"subject": subject, "body": body}

    def _fallback_email(self, name, title, company, icp_topic):
        title_ref = f"As a {title}" if title else "In your role"
        company_ref = f" at {company}" if company else ""
        topic_ref = icp_topic or "improving your workflow"
        subject = f"Quick question about {topic_ref}"
        body = (
            f"Hi {name},\n\n"
            f"{title_ref}{company_ref}, I thought you might be interested in how "
            f"{self.sender_company} is helping teams with {topic_ref}.\n\n"
            f"Would a brief 15-minute call next week work for you?\n\n"
            f"{self._signature()}"
        )
        return {"subject": subject, "body": body}


# ═══════════════════════════════════════════════════════════════════════════
# LEAD NORMALIZATION (handles different pipeline output formats)
# ═══════════════════════════════════════════════════════════════════════════

def normalize_lead(lead: Dict, pipeline_source: str = "") -> Dict:
    """
    Normalize a lead dict from any pipeline into a common format.

    Pipeline 1 format: {"lead": {"name", "title", "company_name", "email",
                                  "linkedin_url", "signal_type"}, "confidence_score", "tier"}
    Pipeline 2 format: {"name", "title", "company"/"company_name", "email",
                         "linkedin_url", "industry", "confidence_score"}
    Pipeline 3 format: {"name", "title", "company", "email", "linkedin_url",
                         "intent_analysis": {"intent_score", "signals"}, "comment_text"}

    Returns a flat dict with: name, title, company, email, linkedin_url,
                              industry, score, signal_type, tier, signals,
                              comment_text, intent_analysis
    """
    # Pipeline 1 wraps lead data inside a "lead" sub-dict
    if "lead" in lead and isinstance(lead["lead"], dict):
        inner = lead["lead"]
        return {
            "name": inner.get("name", ""),
            "title": inner.get("title", ""),
            "company": inner.get("company_name", "") or inner.get("company", ""),
            "email": inner.get("email", ""),
            "linkedin_url": inner.get("linkedin_url", ""),
            "industry": inner.get("industry", ""),
            "score": lead.get("confidence_score", 0),
            "signal_type": inner.get("signal_type", ""),
            "tier": lead.get("tier", ""),
            "signals": [],
            "comment_text": "",
            "intent_analysis": {},
            "company_profile": lead.get("company_profile") or inner.get("company_profile") or {},
            "company_intelligence": lead.get("company_intelligence") or inner.get("company_intelligence") or {},
        }

    # Pipeline 2 — flat dict, company might be dict or string
    company = lead.get("company", "") or lead.get("company_name", "")
    if isinstance(company, dict):
        company = company.get("name", "")

    # Pipeline 3 — has intent_analysis
    intent = lead.get("intent_analysis", {})

    # Score: pick whichever is available
    score = (
        intent.get("intent_score")
        or lead.get("intent_score")
        or lead.get("confidence_score")
        or lead.get("score")
        or 0
    )

    return {
        "name": lead.get("name", ""),
        "title": lead.get("title", ""),
        "company": company,
        "email": lead.get("email", ""),
        "linkedin_url": lead.get("linkedin_url", ""),
        "industry": lead.get("industry", ""),
        "score": score,
        "signal_type": lead.get("signal_type", ""),
        "tier": lead.get("tier", ""),
        "signals": intent.get("signals", []) or lead.get("signals_found", []) or [],
        "comment_text": lead.get("comment_text", ""),
        "intent_analysis": intent,
        "company_profile": lead.get("company_profile") or {},
        "company_intelligence": lead.get("company_intelligence") or {},
    }


# ═══════════════════════════════════════════════════════════════════════════
# DRAFTING  (called from pipeline_runner.py — Step 8)
# ═══════════════════════════════════════════════════════════════════════════

def draft_emails(
    leads: List[Dict],
    icp_topic: str = "",
    job_id: str = "",
    pipeline_source: str = "",
    sender_name: str = "",
    sender_company: str = "",
) -> Dict:
    """
    Generate personalised draft emails for each lead from ANY pipeline.
    Drafts are stored in a JSON file under email_drafts/<job_id>.json
    so the frontend can fetch, display, edit, and send them.

    Args:
        leads:           Raw lead dicts (format varies by pipeline).
        icp_topic:       ICP topic for personalisation.
        job_id:          Unique identifier for this batch (used as filename).
        pipeline_source: "pipeline1", "pipeline2", or "pipeline3".

    Returns:
        Dict with summary stats + path to drafts file.
    """
    generator = OutreachEmailGenerator(
        sender_name=sender_name,
        sender_company=sender_company,
    )
    validator = EmailValidator()
    strict_validation = os.getenv("EMAIL_DRAFT_STRICT_VALIDATION", "false").lower() in {"1", "true", "yes"}

    result = DraftBatchResult(total=len(leads))
    drafts: List[dict] = []

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    file_id = job_id or f"drafts_{timestamp}"
    drafts_path = DRAFTS_DIR / f"{file_id}.json"

    print(f"\n📝 Generating email drafts for {len(leads)} leads"
          f" ({pipeline_source or 'unknown pipeline'})...\n")

    for idx, raw_lead in enumerate(leads, 1):
        # Normalize to a common shape regardless of pipeline
        lead = normalize_lead(raw_lead, pipeline_source)
        to_email = lead.get("email", "")
        name = lead.get("name") or "Unknown"

        if not to_email or to_email == "N/A":
            logger.info(f"   {idx}/{len(leads)} — {name}: no email, skipping")
            result.skipped_no_email += 1
            continue

        # ── Validate email ───────────────────────────────────────────
        try:
            domain = to_email.split("@", 1)[1].lower() if "@" in to_email else ""
            validation = None
            if not validator._validate_syntax(to_email):
                validation_status = EmailStatus.INVALID
                validation_score = 0
            elif domain and validator._is_disposable(domain):
                validation_status = EmailStatus.DISPOSABLE
                validation_score = 0
            elif strict_validation:
                validation = validator.validate(to_email)
                validation_status = validation.status
                validation_score = validation.confidence_score
            else:
                validation_status = EmailStatus.VALID
                validation_score = 90

            if validation_status in (EmailStatus.INVALID, EmailStatus.DISPOSABLE):
                logger.warning(
                    f"   {idx}/{len(leads)} — {name}: invalid ({to_email})")
                result.invalid_email += 1
                drafts.append(EmailDraft(
                    id=str(uuid.uuid4()),
                    lead_name=name,
                    lead_title=lead.get("title", ""),
                    lead_company=lead.get("company", ""),
                    to_email=to_email,
                    subject="",
                    body="",
                    score=lead.get("score", 0),
                    linkedin_url=lead.get("linkedin_url", ""),
                    pipeline_source=pipeline_source,
                    status="invalid_email",
                    error=f"{validation_status.value} (score {validation_score})",
                    created_at=datetime.now().isoformat(),
                ).to_dict())
                continue
        except Exception as val_err:
            logger.warning(f"   Validation error for {to_email}: {val_err}")

        # ── Generate draft ───────────────────────────────────────────
        email_content = generator.generate(lead, icp_topic)

        draft = EmailDraft(
            id=str(uuid.uuid4()),
            lead_name=name,
            lead_title=lead.get("title", ""),
            lead_company=lead.get("company", ""),
            to_email=to_email,
            subject=email_content["subject"],
            body=email_content["body"],
            score=lead.get("score", 0),
            linkedin_url=lead.get("linkedin_url", ""),
            pipeline_source=pipeline_source,
            status="draft",
            created_at=datetime.now().isoformat(),
        )
        drafts.append(draft.to_dict())
        result.drafted += 1
        print(f"   ✅ {idx}/{len(leads)} — Draft for {name} <{to_email}>")

        # Small delay if using LLM rate limits
        if idx < len(leads):
            time.sleep(0.3)

    # ── Persist drafts to disk ───────────────────────────────────────
    with open(drafts_path, "w", encoding="utf-8") as f:
        json.dump(drafts, f, indent=2, ensure_ascii=False)

    result.drafts_file = str(drafts_path)
    print(f"\n📁 Drafts saved to: {drafts_path}")
    return result.summary_dict()


# ═══════════════════════════════════════════════════════════════════════════
# DRAFT MANAGEMENT  (called from FastAPI endpoints)
# ═══════════════════════════════════════════════════════════════════════════

def list_draft_files() -> List[str]:
    """Return all draft batch files (newest first)."""
    files = sorted(DRAFTS_DIR.glob("*.json"), key=os.path.getmtime, reverse=True)
    return [f.stem for f in files]


def load_drafts(file_id: str) -> List[dict]:
    """Load drafts from a specific batch file."""
    path = DRAFTS_DIR / f"{file_id}.json"
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_drafts(file_id: str, drafts: List[dict]):
    """Persist updated drafts back to disk."""
    path = DRAFTS_DIR / f"{file_id}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(drafts, f, indent=2, ensure_ascii=False)


def update_draft(file_id: str, draft_id: str,
                 new_subject: str = None, new_body: str = None) -> dict:
    """Update subject/body of a draft. Returns updated draft or error."""
    drafts = load_drafts(file_id)
    for d in drafts:
        if d["id"] == draft_id:
            if new_subject is not None:
                d["subject"] = new_subject
            if new_body is not None:
                d["body"] = new_body
            _save_drafts(file_id, drafts)
            return d
    return {"error": "Draft not found"}


def send_draft(file_id: str, draft_id: str) -> dict:
    """Send a single draft email via Gmail SMTP. Updates status on disk."""
    drafts = load_drafts(file_id)
    target = None
    for d in drafts:
        if d["id"] == draft_id:
            target = d
            break

    if not target:
        return {"success": False, "error": "Draft not found"}

    if target["status"] == "sent":
        return {"success": False, "error": "Already sent"}

    if not target.get("to_email"):
        return {"success": False, "error": "No recipient email"}

    sender = EmailSenderTool()
    if not sender.gmail_provider:
        return {"success": False,
                "error": "Gmail not configured (set GMAIL_EMAIL + GMAIL_APP_PASSWORD)"}

    sender_name = os.getenv("SENDER_NAME", os.getenv("GMAIL_EMAIL", ""))

    try:
        success = sender.send_email(
            to_email=target["to_email"],
            subject=target["subject"],
            body=target["body"],
            from_name=sender_name,
        )

        if success:
            target["status"] = "sent"
            target["sent_at"] = datetime.now().isoformat()
            _save_drafts(file_id, drafts)
            return {"success": True, "message": f"Email sent to {target['to_email']}"}
        else:
            target["status"] = "failed"
            target["error"] = "send_email returned False"
            _save_drafts(file_id, drafts)
            return {"success": False, "error": "Send failed — check Gmail config"}

    except Exception as exc:
        target["status"] = "failed"
        target["error"] = str(exc)
        _save_drafts(file_id, drafts)
        return {"success": False, "error": str(exc)}


def send_all_drafts(file_id: str, delay: float = 1.0) -> dict:
    """Send ALL unsent drafts in a batch. Returns summary."""
    drafts = load_drafts(file_id)
    sent = 0
    failed = 0
    skipped = 0

    for d in drafts:
        if d["status"] != "draft":
            skipped += 1
            continue
        result = send_draft(file_id, d["id"])
        if result.get("success"):
            sent += 1
        else:
            failed += 1
        time.sleep(delay)

    return {"sent": sent, "failed": failed, "skipped": skipped}
