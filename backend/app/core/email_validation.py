"""
Email Validation Pipeline
Multi-stage email verification for maximum deliverability
"""

import re
import os
import socket
import smtplib
import logging
from typing import Dict, Optional, List
from dataclasses import dataclass
from enum import Enum

try:
    import dns.resolver
except ImportError:
    dns = None

try:
    import requests
except ImportError:
    requests = None

class EmailStatus(Enum):
    """Email validation status"""
    VALID = "valid"
    INVALID = "invalid"
    RISKY = "risky"
    UNKNOWN = "unknown"
    DISPOSABLE = "disposable"
    CATCH_ALL = "catch_all"

@dataclass
class EmailValidationResult:
    """Result of email validation"""
    email: str
    status: EmailStatus
    is_deliverable: bool
    confidence_score: float  # 0-100
    checks_passed: Dict[str, bool]
    warnings: List[str]
    provider: str  # gmail, outlook, custom, etc.

class EmailValidator:
    """
    Multi-stage email validation pipeline
    
    Stages:
    1. Syntax validation (regex)
    2. Domain validation (DNS MX records)
    3. SMTP validation (mailbox exists)
    4. Disposable email detection
    5. Catch-all detection
    6. Risk scoring
    """
    
    # Common disposable email domains
    DISPOSABLE_DOMAINS = {
        'tempmail.com', 'guerrillamail.com', '10minutemail.com', 'throwaway.email',
        'mailinator.com', 'trashmail.com', 'getnada.com', 'temp-mail.org',
        'sharklasers.com', 'guerrillamailblock.com', 'spam4.me', 'maildrop.cc'
    }
    
    # Common free email providers
    FREE_PROVIDERS = {
        'gmail.com', 'yahoo.com', 'hotmail.com', 'outlook.com', 'aol.com',
        'icloud.com', 'mail.com', 'protonmail.com', 'zoho.com'
    }
    
    def __init__(self):
        self.logger = logging.getLogger(__name__)
    
    def validate(self, email: str) -> EmailValidationResult:
        """
        Run complete validation pipeline
        
        Args:
            email: Email address to validate
        
        Returns:
            EmailValidationResult with all checks
        """
        email = email.lower().strip()
        
        checks_passed = {}
        warnings = []
        confidence_score = 0
        
        # Stage 1: Syntax validation
        syntax_valid = self._validate_syntax(email)
        checks_passed['syntax'] = syntax_valid
        if not syntax_valid:
            return EmailValidationResult(
                email=email,
                status=EmailStatus.INVALID,
                is_deliverable=False,
                confidence_score=0,
                checks_passed=checks_passed,
                warnings=['Invalid email syntax'],
                provider='unknown'
            )
        confidence_score += 20
        
        # Extract domain
        domain = email.split('@')[1]
        provider = self._identify_provider(domain)
        
        # Stage 2: Disposable email detection
        is_disposable = self._is_disposable(domain)
        checks_passed['not_disposable'] = not is_disposable
        if is_disposable:
            return EmailValidationResult(
                email=email,
                status=EmailStatus.DISPOSABLE,
                is_deliverable=False,
                confidence_score=0,
                checks_passed=checks_passed,
                warnings=['Disposable email address'],
                provider=provider
            )
        confidence_score += 20
        
        # Stage 3: DNS MX record validation
        has_mx_records = self._validate_mx_records(domain)
        checks_passed['mx_records'] = bool(has_mx_records)
        if has_mx_records is False:
            return EmailValidationResult(
                email=email,
                status=EmailStatus.INVALID,
                is_deliverable=False,
                confidence_score=20,
                checks_passed=checks_passed,
                warnings=['Domain has no MX records'],
                provider=provider
            )
        if has_mx_records is None:
            warnings.append('MX lookup inconclusive - DNS check timed out or was unavailable')
            confidence_score += 10
        else:
            confidence_score += 20
        
        # Stage 4: SMTP validation (check if mailbox exists)
        smtp_valid = self._validate_smtp(email, domain)
        checks_passed['smtp_valid'] = smtp_valid
        if not smtp_valid:
            warnings.append('SMTP validation failed - mailbox may not exist')
            confidence_score += 10  # Still give some credit
        else:
            confidence_score += 30
        
        # Stage 5: Catch-all detection
        is_catch_all = self._is_catch_all(domain)
        checks_passed['not_catch_all'] = not is_catch_all
        if is_catch_all:
            warnings.append('Domain accepts all emails (catch-all)')
            confidence_score -= 10
        else:
            confidence_score += 10
        
        # Stage 6: Free provider detection
        is_free = domain in self.FREE_PROVIDERS
        checks_passed['is_free_provider'] = is_free
        if is_free:
            warnings.append('Free email provider (lower deliverability for B2B)')
        
        # Determine final status
        if confidence_score >= 80:
            status = EmailStatus.VALID
            is_deliverable = True
        elif confidence_score >= 50:
            status = EmailStatus.RISKY
            is_deliverable = False
        else:
            status = EmailStatus.INVALID
            is_deliverable = False
        
        return EmailValidationResult(
            email=email,
            status=status,
            is_deliverable=is_deliverable,
            confidence_score=min(confidence_score, 100),
            checks_passed=checks_passed,
            warnings=warnings,
            provider=provider
        )
    
    def _validate_syntax(self, email: str) -> bool:
        """Validate email syntax using regex"""
        pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
        return bool(re.match(pattern, email))
    
    def _validate_mx_records(self, domain: str) -> Optional[bool]:
        """Check if domain has valid MX records.

        Returns None when local DNS is inconclusive, so production drafting
        does not reject good Apollo emails because of a temporary DNS timeout.
        """
        if dns is None:
            try:
                socket.getaddrinfo(domain, 25)
                return True
            except Exception:
                return None
        if dns is None:
            return None
        try:
            mx_records = dns.resolver.resolve(domain, 'MX')
            return len(mx_records) > 0
        except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer, dns.resolver.NoNameservers):
            return False
        except Exception as e:
            self.logger.warning(f"MX check failed for {domain}: {e}")
            return None
    
    def _validate_smtp(self, email: str, domain: str) -> bool:
        """
        Validate email via SMTP (check if mailbox exists)
        Note: Some servers block this, so failures are not definitive
        """
        try:
            # Get MX records
            mx_records = dns.resolver.resolve(domain, 'MX')
            mx_host = str(mx_records[0].exchange).rstrip('.')
            
            # Connect to SMTP server
            with smtplib.SMTP(timeout=10) as server:
                server.connect(mx_host)
                server.helo('i2aileads.com')
                server.mail('verify@i2aileads.com')
                code, message = server.rcpt(email)
                
                # 250 = success, 550 = mailbox not found
                return code == 250
                
        except smtplib.SMTPServerDisconnected:
            # Server disconnected - can't verify, assume valid
            return True
        except Exception as e:
            self.logger.debug(f"SMTP check failed for {email}: {e}")
            # Can't verify via SMTP, assume valid (many servers block this)
            return True
    
    def _is_disposable(self, domain: str) -> bool:
        """Check if email is from disposable provider"""
        # Check local list
        if domain in self.DISPOSABLE_DOMAINS:
            return True
        
        # External disposable checks are disabled by default. The free endpoint
        # can return false positives and should not block Apollo-verified leads.
        if os.getenv("EMAIL_VALIDATION_USE_DISPOSABLE_API", "false").lower() in {"1", "true", "yes"}:
            try:
                response = requests.get(
                    f"https://disposable.debounce.io/?email=test@{domain}",
                    timeout=2
                )
                if response.status_code == 200:
                    data = response.json()
                    return data.get('disposable', False)
            except Exception:
                pass
        
        return False
    
    def _is_catch_all(self, domain: str) -> bool:
        """
        Check if domain is catch-all (accepts any email)
        This is done by testing a random email
        """
        try:
            # Generate random email
            import uuid
            random_email = f"test{uuid.uuid4().hex[:8]}@{domain}"
            
            # Get MX records
            mx_records = dns.resolver.resolve(domain, 'MX')
            mx_host = str(mx_records[0].exchange).rstrip('.')
            
            # Try to verify random email
            with smtplib.SMTP(timeout=5) as server:
                server.connect(mx_host)
                server.helo('i2aileads.com')
                server.mail('verify@i2aileads.com')
                code, message = server.rcpt(random_email)
                
                # If random email is accepted, it's catch-all
                return code == 250
                
        except:
            # Can't determine, assume not catch-all
            return False
    
    def _identify_provider(self, domain: str) -> str:
        """Identify email provider"""
        if domain in self.FREE_PROVIDERS:
            return domain
        elif 'google' in domain or 'gmail' in domain:
            return 'gmail'
        elif 'microsoft' in domain or 'outlook' in domain or 'office365' in domain:
            return 'outlook'
        elif 'yahoo' in domain:
            return 'yahoo'
        else:
            return 'custom'


class BulkEmailValidator:
    """Validate multiple emails efficiently"""
    
    def __init__(self):
        self.validator = EmailValidator()
        self.logger = logging.getLogger(__name__)
    
    def validate_batch(self, emails: List[str]) -> Dict[str, EmailValidationResult]:
        """
        Validate multiple emails
        
        Args:
            emails: List of email addresses
        
        Returns:
            Dictionary mapping email to validation result
        """
        results = {}
        
        for email in emails:
            try:
                result = self.validator.validate(email)
                results[email] = result
                
                if result.is_deliverable:
                    self.logger.info(f"✅ Valid: {email} (confidence: {result.confidence_score}%)")
                else:
                    self.logger.warning(f"❌ Invalid: {email} - {result.status.value}")
                    
            except Exception as e:
                self.logger.error(f"Error validating {email}: {e}")
                results[email] = EmailValidationResult(
                    email=email,
                    status=EmailStatus.UNKNOWN,
                    is_deliverable=False,
                    confidence_score=0,
                    checks_passed={},
                    warnings=[f"Validation error: {str(e)}"],
                    provider='unknown'
                )
        
        return results
    
    def get_summary(self, results: Dict[str, EmailValidationResult]) -> Dict:
        """Get summary statistics of validation results"""
        total = len(results)
        valid = sum(1 for r in results.values() if r.status == EmailStatus.VALID)
        invalid = sum(1 for r in results.values() if r.status == EmailStatus.INVALID)
        risky = sum(1 for r in results.values() if r.status == EmailStatus.RISKY)
        disposable = sum(1 for r in results.values() if r.status == EmailStatus.DISPOSABLE)
        
        return {
            'total': total,
            'valid': valid,
            'invalid': invalid,
            'risky': risky,
            'disposable': disposable,
            'valid_rate': (valid / total * 100) if total > 0 else 0,
            'deliverable_rate': (sum(1 for r in results.values() if r.is_deliverable) / total * 100) if total > 0 else 0
        }


# Convenience functions
def validate_email(email: str) -> EmailValidationResult:
    """Quick validation of single email"""
    validator = EmailValidator()
    return validator.validate(email)

def validate_emails(emails: List[str]) -> Dict[str, EmailValidationResult]:
    """Quick validation of multiple emails"""
    bulk_validator = BulkEmailValidator()
    return bulk_validator.validate_batch(emails)
