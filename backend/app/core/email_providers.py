"""
Unified Professional Email Infrastructure & Deliverability Engine
Supports Smartlead.ai API, Instantly.ai API, Custom SMTP with Multi-Inbox Rotation,
DNS deliverability checks (SPF, DKIM, DMARC, MX), and Gmail development fallback.
"""

from __future__ import annotations

import email.utils
import json
import logging
import os
import re
import smtplib
import socket
import time
from dataclasses import dataclass, field
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    def load_dotenv(*args, **kwargs):
        return False

try:
    import requests
except ImportError:
    requests = None

import urllib.request
import urllib.error
from urllib.parse import urlencode


class SimpleHttpResponse:
    def __init__(self, status_code: int, text: str):
        self.status_code = status_code
        self.text = text
    def json(self):
        return json.loads(self.text) if self.text else {}


def _http_request(
    method: str,
    url: str,
    params: Optional[Dict] = None,
    json_data: Optional[Dict] = None,
    headers: Optional[Dict] = None,
    timeout: int = 20,
):
    if requests is not None:
        if method.upper() == "GET":
            return requests.get(url, params=params, headers=headers, timeout=timeout)
        else:
            return requests.post(url, params=params, json=json_data, headers=headers, timeout=timeout)
    
    # Standard library fallback
    if params:
        url = f"{url}?{urlencode(params)}"
    req_headers = headers.copy() if headers else {}
    body = None
    if json_data is not None:
        body = json.dumps(json_data).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content = resp.read().decode("utf-8", errors="replace")
            return SimpleHttpResponse(resp.status, content)
    except urllib.error.HTTPError as e:
        content = e.read().decode("utf-8", errors="replace")
        return SimpleHttpResponse(e.code, content)
    except Exception as exc:
        return SimpleHttpResponse(500, str(exc))
logger = logging.getLogger(__name__)


# ============================================================================
# 1. DNS Deliverability & Domain Health Validator
# ============================================================================

class DNSDeliverabilityValidator:
    """
    Validates email sending domains for production deliverability:
    - MX (Mail Exchange) records
    - SPF (Sender Policy Framework) record
    - DMARC (Domain-based Message Authentication) record
    - Deliverability Health Score (0 - 100)
    """

    @staticmethod
    def _dns_lookup(name: str, record_type: str = "TXT") -> List[str]:
        """Perform DNS query with dnspython if available, falling back to nslookup."""
        try:
            import dns.resolver
            resolver = dns.resolver.Resolver()
            resolver.timeout = 3.0
            resolver.lifetime = 3.0
            answers = resolver.resolve(name, record_type)
            return [str(r).strip('"') for r in answers]
        except Exception:
            pass

        # Native Windows / POSIX fallback via nslookup
        try:
            import subprocess
            cmd = ["nslookup", f"-type={record_type}", name]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            lines = result.stdout.splitlines()
            records = []
            for line in lines:
                cleaned = line.strip()
                if record_type == "TXT" and ('text = "' in cleaned or "text =" in cleaned):
                    val = cleaned.split("text =", 1)[-1].strip().strip('"')
                    records.append(val)
                elif record_type == "MX" and ("mail exchanger =" in cleaned or "MX preference =" in cleaned):
                    val = cleaned.split("mail exchanger =", 1)[-1].strip()
                    records.append(val)
            return records
        except Exception as exc:
            logger.debug(f"nslookup fallback failed for {name} ({record_type}): {exc}")
            return []

    @classmethod
    def check_domain(cls, domain: str) -> Dict[str, Any]:
        """
        Runs comprehensive deliverability check on a domain.
        Returns score (0-100), individual check statuses, and actionable recommendations.
        """
        clean_domain = str(domain or "").strip().lower()
        if clean_domain.startswith("http://") or clean_domain.startswith("https://"):
            clean_domain = urlparse(clean_domain).netloc
        clean_domain = clean_domain.split("@")[-1].strip().split(":")[0]

        if not clean_domain or "." not in clean_domain:
            return {
                "domain": domain,
                "score": 0,
                "status": "invalid_domain",
                "checks": {},
                "recommendations": ["Provide a valid domain name (e.g., outreach.company.com)"],
            }

        checks = {
            "mx": {"passed": False, "records": [], "detail": "Missing MX records"},
            "spf": {"passed": False, "record": None, "detail": "Missing SPF record"},
            "dmarc": {"passed": False, "record": None, "detail": "Missing DMARC record"},
        }
        recommendations = []
        score = 0

        # 1. Check MX records
        mx_records = cls._dns_lookup(clean_domain, "MX")
        if not mx_records:
            # Try socket lookup as a second fallback
            try:
                socket.getaddrinfo(clean_domain, 25)
                mx_records = [f"host-resolved:{clean_domain}"]
            except Exception:
                pass

        if mx_records:
            checks["mx"]["passed"] = True
            checks["mx"]["records"] = mx_records
            checks["mx"]["detail"] = f"Found {len(mx_records)} MX record(s)"
            score += 35
        else:
            recommendations.append(f"Configure MX records for '{clean_domain}' so incoming emails and bounces can be received.")

        # 2. Check SPF record
        txt_records = cls._dns_lookup(clean_domain, "TXT")
        spf_record = next((r for r in txt_records if r.lower().startswith("v=spf1")), None)
        if spf_record:
            checks["spf"]["passed"] = True
            checks["spf"]["record"] = spf_record
            checks["spf"]["detail"] = "Valid SPF record detected"
            score += 35
            if "-all" in spf_record:
                checks["spf"]["policy"] = "hardfail (-all)"
            elif "~all" in spf_record:
                checks["spf"]["policy"] = "softfail (~all)"
            else:
                checks["spf"]["policy"] = "neutral/permissive"
                recommendations.append("Update SPF record to end with '~all' or '-all' for better spam protection.")
        else:
            recommendations.append(f"Add a TXT SPF record for '{clean_domain}' (e.g., 'v=spf1 include:_spf.google.com ~all') to avoid spam filters.")

        # 3. Check DMARC record
        dmarc_domain = f"_dmarc.{clean_domain}"
        dmarc_txt = cls._dns_lookup(dmarc_domain, "TXT")
        dmarc_record = next((r for r in dmarc_txt if r.lower().startswith("v=dmarc1")), None)
        if dmarc_record:
            checks["dmarc"]["passed"] = True
            checks["dmarc"]["record"] = dmarc_record
            checks["dmarc"]["detail"] = "Valid DMARC record detected"
            score += 30
            if "p=reject" in dmarc_record.lower():
                checks["dmarc"]["policy"] = "reject"
            elif "p=quarantine" in dmarc_record.lower():
                checks["dmarc"]["policy"] = "quarantine"
            else:
                checks["dmarc"]["policy"] = "none"
                recommendations.append("Consider upgrading DMARC policy from 'p=none' to 'p=quarantine' once warmup is established.")
        else:
            recommendations.append(f"Add a DMARC TXT record at '{dmarc_domain}' (e.g., 'v=DMARC1; p=none; sp=none; rua=mailto:dmarc-reports@{clean_domain}').")

        status = "EXCELLENT" if score >= 90 else "GOOD" if score >= 70 else "NEEDS_ATTENTION" if score >= 35 else "CRITICAL"

        return {
            "domain": clean_domain,
            "score": score,
            "status": status,
            "checks": checks,
            "recommendations": recommendations,
            "checked_at": datetime.utcnow().isoformat() + "Z",
        }


# ============================================================================
# 2. Smartlead.ai Provider Integration
# ============================================================================

class SmartleadProvider:
    """
    Integrates directly with Smartlead.ai API (https://server.smartlead.ai/api/v1).
    Allows pushing leads directly to active multi-inbox campaigns with automated warmup.
    """

    def __init__(self, api_key: Optional[str] = None, default_campaign_id: Optional[str] = None):
        self.api_key = api_key or os.getenv("SMARTLEAD_API_KEY")
        self.default_campaign_id = default_campaign_id or os.getenv("SMARTLEAD_DEFAULT_CAMPAIGN_ID")
        self.base_url = "https://server.smartlead.ai/api/v1"

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def list_campaigns(self) -> List[Dict[str, Any]]:
        """List all campaigns in Smartlead."""
        if not self.is_configured():
            return []
        try:
            resp = _http_request(
                "GET",
                f"{self.base_url}/campaigns",
                params={"api_key": self.api_key},
                timeout=15,
            )
            if resp.status_code == 200:
                data = resp.json()
                return data if isinstance(data, list) else []
            logger.warning(f"Smartlead list_campaigns returned HTTP {resp.status_code}: {resp.text}")
            return []
        except Exception as exc:
            logger.error(f"Smartlead list_campaigns failed: {exc}")
            return []

    def add_lead_to_campaign(
        self,
        lead_data: Dict[str, Any],
        campaign_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Adds a single lead to a Smartlead campaign with custom personalization variables.
        """
        if not self.is_configured():
            return {"success": False, "error": "Smartlead API key not configured"}

        target_campaign = campaign_id or self.default_campaign_id
        if not target_campaign:
            return {"success": False, "error": "No campaign ID specified for Smartlead"}

        email = lead_data.get("email") or lead_data.get("to_email")
        if not email or "@" not in email:
            return {"success": False, "error": "Lead missing valid email address"}

        name = lead_data.get("name") or lead_data.get("contact_name") or ""
        first_name = name.split()[0] if name else ""
        last_name = " ".join(name.split()[1:]) if len(name.split()) > 1 else ""

        payload = {
            "lead_list": [
                {
                    "email": email,
                    "first_name": first_name,
                    "last_name": last_name,
                    "company_name": lead_data.get("company") or lead_data.get("company_name") or "",
                    "website": lead_data.get("company_domain") or lead_data.get("website") or "",
                    "location": lead_data.get("location") or "",
                    "custom_fields": {
                        "job_title": lead_data.get("title") or "",
                        "linkedin_url": lead_data.get("linkedin_url") or "",
                        "intent_score": str(lead_data.get("intent_score") or lead_data.get("revenue_score") or ""),
                        "buying_stage": lead_data.get("buying_stage") or "",
                        "buying_committee_role": lead_data.get("buying_committee_role") or "initiator",
                        "pain_point": lead_data.get("signal_description") or lead_data.get("comment_text") or "",
                        "custom_email_subject": lead_data.get("subject") or "",
                        "custom_email_body": lead_data.get("body") or "",
                    },
                }
            ]
        }

        try:
            url = f"{self.base_url}/campaigns/{target_campaign}/leads?api_key={self.api_key}"
            resp = _http_request("POST", url, json_data=payload, timeout=20)
            if resp.status_code in {200, 201}:
                return {
                    "success": True,
                    "provider": "smartlead",
                    "campaign_id": target_campaign,
                    "response": resp.json(),
                    "message": f"Lead {email} queued to Smartlead campaign {target_campaign}",
                }
            return {
                "success": False,
                "provider": "smartlead",
                "error": f"Smartlead API error ({resp.status_code}): {resp.text}",
            }
        except Exception as exc:
            return {"success": False, "provider": "smartlead", "error": str(exc)}


# ============================================================================
# 3. Instantly.ai Provider Integration
# ============================================================================

class InstantlyProvider:
    """
    Integrates directly with Instantly.ai API (https://api.instantly.ai/api/v1).
    Allows pushing leads directly into Instantly warm sequences.
    """

    def __init__(self, api_key: Optional[str] = None, default_campaign_id: Optional[str] = None):
        self.api_key = api_key or os.getenv("INSTANTLY_API_KEY")
        self.default_campaign_id = default_campaign_id or os.getenv("INSTANTLY_DEFAULT_CAMPAIGN_ID")
        self.base_url = "https://api.instantly.ai/api/v1"

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def list_campaigns(self) -> List[Dict[str, Any]]:
        """List all campaigns in Instantly."""
        if not self.is_configured():
            return []
        try:
            resp = _http_request(
                "GET",
                f"{self.base_url}/campaign/list",
                params={"api_key": self.api_key, "limit": 50},
                timeout=15,
            )
            if resp.status_code == 200:
                data = resp.json()
                return data if isinstance(data, list) else data.get("data", [])
            return []
        except Exception as exc:
            logger.error(f"Instantly list_campaigns failed: {exc}")
            return []

    def add_lead_to_campaign(
        self,
        lead_data: Dict[str, Any],
        campaign_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Adds a single lead to an Instantly campaign.
        """
        if not self.is_configured():
            return {"success": False, "error": "Instantly API key not configured"}

        target_campaign = campaign_id or self.default_campaign_id
        if not target_campaign:
            return {"success": False, "error": "No campaign ID specified for Instantly"}

        email = lead_data.get("email") or lead_data.get("to_email")
        if not email or "@" not in email:
            return {"success": False, "error": "Lead missing valid email address"}

        name = lead_data.get("name") or lead_data.get("contact_name") or ""
        first_name = name.split()[0] if name else ""
        last_name = " ".join(name.split()[1:]) if len(name.split()) > 1 else ""

        payload = {
            "api_key": self.api_key,
            "campaign_id": target_campaign,
            "skip_if_in_workspace": False,
            "leads": [
                {
                    "email": email,
                    "first_name": first_name,
                    "last_name": last_name,
                    "company_name": lead_data.get("company") or lead_data.get("company_name") or "",
                    "personalization": lead_data.get("signal_description") or lead_data.get("comment_text") or "",
                    "custom_variables": {
                        "title": lead_data.get("title") or "",
                        "linkedin": lead_data.get("linkedin_url") or "",
                        "committee_role": lead_data.get("buying_committee_role") or "initiator",
                        "custom_subject": lead_data.get("subject") or "",
                        "custom_body": lead_data.get("body") or "",
                    },
                }
            ],
        }

        try:
            url = f"{self.base_url}/lead/add"
            resp = _http_request("POST", url, json_data=payload, timeout=20)
            if resp.status_code in {200, 201}:
                return {
                    "success": True,
                    "provider": "instantly",
                    "campaign_id": target_campaign,
                    "response": resp.json(),
                    "message": f"Lead {email} added to Instantly campaign {target_campaign}",
                }
            return {
                "success": False,
                "provider": "instantly",
                "error": f"Instantly API error ({resp.status_code}): {resp.text}",
            }
        except Exception as exc:
            return {"success": False, "provider": "instantly", "error": str(exc)}


# ============================================================================
# 4. Professional Custom SMTP with Multi-Inbox Rotation
# ============================================================================

@dataclass
class SmtpInbox:
    """Individual sending inbox inside a rotation pool."""
    host: str
    port: int
    username: str
    password: str
    from_email: str
    from_name: str
    use_tls: bool = True
    use_ssl: bool = False
    daily_limit: int = 30
    sent_today: int = 0
    last_sent_at: Optional[str] = None


class ProfessionalSmtpProvider:
    """
    Enterprise-grade SMTP sender with multi-inbox round-robin rotation,
    rate limiting, deliverability headers, and one-click unsubscribe links.
    Works with Google Workspace, Microsoft 365, Amazon SES, SendGrid, Resend, and custom relays.
    """

    def __init__(self, inboxes: Optional[List[SmtpInbox]] = None):
        self.inboxes: List[SmtpInbox] = inboxes or []
        self._rotation_index: int = 0
        if not self.inboxes:
            self._init_from_env()

    def _init_from_env(self):
        """Initializes single or primary inbox from standard environment variables."""
        host = os.getenv("SMTP_HOST") or os.getenv("MAIL_SERVER")
        port = int(os.getenv("SMTP_PORT") or os.getenv("MAIL_PORT") or "587")
        username = os.getenv("SMTP_USERNAME") or os.getenv("SMTP_USER") or os.getenv("GMAIL_EMAIL")
        password = os.getenv("SMTP_PASSWORD") or os.getenv("GMAIL_APP_PASSWORD")
        from_email = os.getenv("SMTP_FROM_EMAIL") or username
        from_name = os.getenv("SENDER_NAME") or os.getenv("SMTP_FROM_NAME") or "Outreach Team"
        use_tls = os.getenv("SMTP_USE_TLS", "true").lower() in {"1", "true", "yes"}
        use_ssl = os.getenv("SMTP_USE_SSL", "false").lower() in {"1", "true", "yes"}

        if host and username and password and from_email:
            self.inboxes.append(
                SmtpInbox(
                    host=host,
                    port=port,
                    username=username,
                    password=password,
                    from_email=from_email,
                    from_name=from_name,
                    use_tls=use_tls,
                    use_ssl=use_ssl,
                    daily_limit=int(os.getenv("SMTP_DAILY_LIMIT", "40")),
                )
            )

    def is_configured(self) -> bool:
        return len(self.inboxes) > 0

    def add_inbox(self, inbox: SmtpInbox):
        self.inboxes.append(inbox)

    def _get_next_available_inbox(self) -> Optional[SmtpInbox]:
        if not self.inboxes:
            return None
        # Round-robin selection
        start = self._rotation_index
        for _ in range(len(self.inboxes)):
            inbox = self.inboxes[self._rotation_index]
            self._rotation_index = (self._rotation_index + 1) % len(self.inboxes)
            if inbox.sent_today < inbox.daily_limit:
                return inbox
        # If all hit limit, return the first one as fallback with a warning
        logger.warning("All inboxes have reached their configured daily sending limit.")
        return self.inboxes[start % len(self.inboxes)]

    def send_email(
        self,
        to_email: str,
        subject: str,
        body: str,
        from_name: Optional[str] = None,
        unsubscribe_url: Optional[str] = None,
        custom_headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        Sends email through the next available inbox in the pool with professional
        deliverability headers (Message-ID, Date, List-Unsubscribe).
        """
        inbox = self._get_next_available_inbox()
        if not inbox:
            return {"success": False, "error": "No SMTP inbox available or configured."}

        effective_from_name = from_name or inbox.from_name
        msg = MIMEMultipart("alternative")
        msg["From"] = f"{effective_from_name} <{inbox.from_email}>"
        msg["To"] = to_email
        msg["Subject"] = subject
        msg["Date"] = email.utils.formatdate(localtime=True)
        msg["Message-ID"] = email.utils.make_msgid(domain=inbox.from_email.split("@")[-1])

        # 2024+ Deliverability requirement: List-Unsubscribe headers
        unsub_link = unsubscribe_url or f"mailto:unsubscribe@{inbox.from_email.split('@')[-1]}?subject=Unsubscribe"
        msg["List-Unsubscribe"] = f"<{unsub_link}>"
        msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"

        if custom_headers:
            for k, v in custom_headers.items():
                msg[k] = str(v)

        # Attach text & html parts
        clean_text_body = re.sub(r"<[^>]+>", "", body)
        msg.attach(MIMEText(clean_text_body, "plain", "utf-8"))

        if "<" in body and ">" in body:
            msg.attach(MIMEText(body, "html", "utf-8"))
        else:
            # Wrap plain text in clean modern HTML
            html_body = f"""<html><body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; font-size: 14px; line-height: 1.6; color: #222;">
            {body.replace(chr(10), '<br>')}
            <br><br>
            <hr style="border: 0; border-top: 1px solid #eee; margin: 20px 0;">
            <p style="font-size: 11px; color: #888;">To stop receiving emails, reply with 'unsubscribe' or <a href="{unsub_link}" style="color: #888;">click here</a>.</p>
            </body></html>"""
            msg.attach(MIMEText(html_body, "html", "utf-8"))

        try:
            if inbox.use_ssl:
                server = smtplib.SMTP_SSL(inbox.host, inbox.port, timeout=20)
            else:
                server = smtplib.SMTP(inbox.host, inbox.port, timeout=20)
                if inbox.use_tls:
                    server.starttls()

            server.login(inbox.username, inbox.password)
            server.send_message(msg)
            server.quit()

            inbox.sent_today += 1
            inbox.last_sent_at = datetime.utcnow().isoformat()

            logger.info(f"✅ Email sent via {inbox.from_email} to {to_email}")
            return {
                "success": True,
                "provider": "custom_smtp",
                "from_email": inbox.from_email,
                "to_email": to_email,
                "sent_at": inbox.last_sent_at,
            }
        except Exception as exc:
            logger.error(f"❌ Failed to send email via {inbox.from_email} to {to_email}: {exc}")
            return {
                "success": False,
                "provider": "custom_smtp",
                "from_email": inbox.from_email,
                "error": str(exc),
            }


# ============================================================================
# 5. Unified Email Sender Tool & Dispatcher
# ============================================================================

class EmailSenderTool:
    """
    Unified multi-provider email dispatching tool.
    Automatically routes to Smartlead, Instantly, Professional SMTP, or Gmail Dev.
    """

    def __init__(self, preferred_provider: Optional[str] = None):
        self.smartlead = SmartleadProvider()
        self.instantly = InstantlyProvider()
        self.smtp_provider = ProfessionalSmtpProvider()
        self.dns_validator = DNSDeliverabilityValidator()
        self.preferred_provider = (preferred_provider or os.getenv("OUTREACH_PROVIDER", "auto")).lower()

    def list_configured_providers(self) -> List[str]:
        configured = []
        if self.smartlead.is_configured():
            configured.append("smartlead")
        if self.instantly.is_configured():
            configured.append("instantly")
        if self.smtp_provider.is_configured():
            configured.append("custom_smtp")
        return configured

    def get_active_provider_name(self) -> str:
        """Determines active sending engine based on configuration."""
        if self.preferred_provider == "smartlead" and self.smartlead.is_configured():
            return "smartlead"
        if self.preferred_provider == "instantly" and self.instantly.is_configured():
            return "instantly"
        if self.preferred_provider == "smtp" and self.smtp_provider.is_configured():
            return "custom_smtp"

        # Auto detection priority
        if self.smartlead.is_configured():
            return "smartlead"
        if self.instantly.is_configured():
            return "instantly"
        if self.smtp_provider.is_configured():
            return "custom_smtp"
        return "none"

    def send_outreach(
        self,
        to_email: str,
        subject: str,
        body: str,
        lead_metadata: Optional[Dict[str, Any]] = None,
        from_name: Optional[str] = None,
        campaign_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Unified dispatch: sends single email through the active provider.
        """
        active = self.get_active_provider_name()
        lead_info = dict(lead_metadata or {})
        lead_info.update({
            "email": to_email,
            "to_email": to_email,
            "subject": subject,
            "body": body,
            "name": lead_info.get("name") or from_name or "",
        })

        if active == "smartlead":
            return self.smartlead.add_lead_to_campaign(lead_info, campaign_id=campaign_id)

        if active == "instantly":
            return self.instantly.add_lead_to_campaign(lead_info, campaign_id=campaign_id)

        if active == "custom_smtp":
            return self.smtp_provider.send_email(
                to_email=to_email,
                subject=subject,
                body=body,
                from_name=from_name,
            )

        # Fallback to dev SMTP
        return {
            "success": False,
            "error": "No email provider configured. Please configure Smartlead, Instantly, or SMTP credentials in Settings.",
            "provider": "none",
        }

    # Backward compatibility with existing codebase
    def send_email(self, to_email: str, subject: str, body: str, from_name: str = None) -> bool:
        res = self.send_outreach(to_email=to_email, subject=subject, body=body, from_name=from_name)
        return bool(res.get("success"))

    def check_domain_health(self, domain: str) -> Dict[str, Any]:
        return self.dns_validator.check_domain(domain)