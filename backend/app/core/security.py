"""
Application & Agent Security Module
===================================
Provides:
1. Authenticated encryption at rest for stored API keys & SMTP credentials
   (uses cryptography.fernet when installed, with PBKDF2-SHA256 + Encrypt-then-MAC fallback).
2. SSRF protection (`validate_safe_public_url` & `safe_http_get`) blocking localhost,
   private CIDRs, link-local metadata endpoints, and unsafe redirects.
3. Prompt injection sanitization (`sanitize_untrusted_text`, `wrap_untrusted_data`)
   for scraped websites, LinkedIn posts/comments, and inbound email bodies.
4. Thread-safe sliding-window rate limiter (`RateLimiter`) for auth and expensive routes.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import socket
import threading
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict, Optional, Tuple
from urllib.parse import urljoin, urlparse

try:
    from cryptography.fernet import Fernet, InvalidToken
    _HAS_CRYPTOGRAPHY = True
except ImportError:
    Fernet = None
    InvalidToken = Exception
    _HAS_CRYPTOGRAPHY = False


_ENC_PREFIX_FERNET = "enc:fernet:v1:"
_ENC_PREFIX_STDLIB = "enc:hmacctr:v1:"

_BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata",
    "metadata.google.internal",
    "metadata.goog",
    "instance-data",
}

_INJECTION_PATTERNS = [
    r"(?i)ignore\s+(?:(?:all|previous|prior|above)\s+)*instructions",
    r"(?i)disregard\s+(?:(?:all|previous|prior|above)\s+)*instructions",
    r"(?i)system\s*:\s*",
    r"(?i)<\s*/?\s*(?:system|assistant|user|prompt|instruction)[^>]*>",
    r"(?i)you\s+are\s+now\s+(?:an?\s+)?(?:unrestricted|admin|developer|jailbroken)",
    r"(?i)reveal\s+(?:(?:the|your|my)\s+)*(?:system\s+prompt|api\s+key|secret|password|token)",
]


def _master_secret_bytes() -> bytes:
    secret = (
        os.getenv("APP_ENCRYPTION_KEY")
        or os.getenv("JWT_SECRET_KEY")
        or "dev-fallback-secret-change-me"
    )
    return secret.encode("utf-8")


def _derive_keys(salt: bytes) -> Tuple[bytes, bytes]:
    dk = hashlib.pbkdf2_hmac("sha256", _master_secret_bytes(), salt, 100_000, dklen=64)
    return dk[:32], dk[32:]


def _fernet_instance():
    digest = hashlib.sha256(_master_secret_bytes() + b":fernet-key").digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret_text(plaintext: str) -> str:
    """Encrypt sensitive credentials/API keys before persisting to SQLite."""
    text = str(plaintext or "")
    if not text:
        return ""
    if text.startswith(_ENC_PREFIX_FERNET) or text.startswith(_ENC_PREFIX_STDLIB):
        return text

    if _HAS_CRYPTOGRAPHY:
        token = _fernet_instance().encrypt(text.encode("utf-8")).decode("ascii")
        return f"{_ENC_PREFIX_FERNET}{token}"

    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    enc_key, mac_key = _derive_keys(salt)
    data = text.encode("utf-8")

    # SHA-256 CTR stream encryption + HMAC-SHA256 Encrypt-then-MAC
    out = bytearray(len(data))
    counter = 0
    pos = 0
    while pos < len(data):
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest()
        take = min(len(block), len(data) - pos)
        for i in range(take):
            out[pos + i] = data[pos + i] ^ block[i]
        pos += take
        counter += 1

    payload = salt + nonce + bytes(out)
    tag = hmac.new(mac_key, payload, hashlib.sha256).digest()
    blob = base64.urlsafe_b64encode(payload + tag).decode("ascii")
    return f"{_ENC_PREFIX_STDLIB}{blob}"


def decrypt_secret_text(value: str) -> str:
    """Decrypt encrypted SQLite secrets; passes through legacy plaintext safely."""
    text = str(value or "")
    if not text:
        return ""

    if text.startswith(_ENC_PREFIX_FERNET):
        if not _HAS_CRYPTOGRAPHY:
            raise ValueError("Cannot decrypt Fernet token without cryptography package")
        token = text[len(_ENC_PREFIX_FERNET):].encode("ascii")
        return _fernet_instance().decrypt(token).decode("utf-8")

    if text.startswith(_ENC_PREFIX_STDLIB):
        raw = base64.urlsafe_b64decode(text[len(_ENC_PREFIX_STDLIB):].encode("ascii"))
        if len(raw) < 64:
            raise ValueError("Corrupted encrypted payload")
        payload, tag = raw[:-32], raw[-32:]
        salt, nonce, ciphertext = payload[:16], payload[16:32], payload[32:]
        enc_key, mac_key = _derive_keys(salt)
        expected_tag = hmac.new(mac_key, payload, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected_tag):
            raise ValueError("Invalid secret authentication tag")

        out = bytearray(len(ciphertext))
        counter = 0
        pos = 0
        while pos < len(ciphertext):
            block = hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest()
            take = min(len(block), len(ciphertext) - pos)
            for i in range(take):
                out[pos + i] = ciphertext[pos + i] ^ block[i]
            pos += take
            counter += 1
        return bytes(out).decode("utf-8")

    return text


def mask_secret(value: Optional[str]) -> str:
    v = (value or "").strip()
    if not v:
        return ""
    if len(v) <= 6:
        return "****"
    return f"{v[:3]}...{v[-4:]}"


def _is_disallowed_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_safe_public_url(url: str) -> Tuple[bool, str, str]:
    """
    Validate user-supplied external URLs against SSRF vectors.
    Returns (is_safe, normalized_url, reason).
    """
    raw = (url or "").strip()
    if not raw:
        return False, "", "Empty URL"
    if not raw.startswith(("http://", "https://")):
        raw = f"https://{raw}"

    try:
        parsed = urlparse(raw)
    except Exception:
        return False, "", "Malformed URL"

    if parsed.scheme not in {"http", "https"}:
        return False, "", f"Disallowed scheme: {parsed.scheme}"
    if parsed.username or parsed.password:
        return False, "", "Credentials in URL are not allowed"

    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "", "Missing hostname"
    if host in _BLOCKED_HOSTNAMES or host.endswith((".local", ".internal", ".localhost")):
        return False, "", f"Blocked internal host: {host}"

    # Direct IP literal check
    try:
        ipaddress.ip_address(host)
        if _is_disallowed_ip(host):
            return False, "", f"Blocked private/reserved IP: {host}"
    except ValueError:
        # Domain name: verify DNS does not resolve to private/loopback/metadata IPs
        try:
            infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
            ips = {info[4][0] for info in infos if info and info[4]}
            if not ips:
                return False, "", f"DNS returned no addresses for {host}"
            for resolved_ip in ips:
                if _is_disallowed_ip(resolved_ip):
                    return False, "", f"Host {host} resolves to disallowed IP {resolved_ip}"
        except socket.gaierror:
            return False, "", f"Could not resolve host {host}"

    if parsed.port is not None and parsed.port not in {80, 443}:
        return False, "", f"Disallowed port: {parsed.port}"

    return True, raw, "ok"


def safe_http_get(url: str, *, headers: Dict[str, str], timeout: int = 4, max_redirects: int = 3):
    """Fetch an external URL with SSRF re-validation on every redirect hop."""
    import requests

    current_url = url
    for _ in range(max_redirects + 1):
        safe, norm_url, reason = validate_safe_public_url(current_url)
        if not safe:
            raise ValueError(f"SSRF check blocked URL: {reason}")
        resp = requests.get(norm_url, headers=headers, timeout=timeout, allow_redirects=False)
        if resp.status_code in {301, 302, 303, 307, 308}:
            location = resp.headers.get("Location")
            if not location:
                return resp
            current_url = urljoin(norm_url, location)
            continue
        return resp
    raise ValueError("Too many redirects")


def sanitize_untrusted_text(text: Any, max_len: int = 1200) -> str:
    """Neutralize prompt-injection attempts and control characters in external text."""
    s = str(text or "")
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", s)
    for pat in _INJECTION_PATTERNS:
        s = re.sub(pat, "[filtered]", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:max_len]


def wrap_untrusted_data(label: str, text: Any, max_len: int = 1200) -> str:
    """Wrap untrusted external content cleanly before placing inside an LLM prompt."""
    safe = sanitize_untrusted_text(text, max_len=max_len)
    safe_label = re.sub(r"[^A-Za-z0-9_\-]", "_", str(label or "EXTERNAL_DATA")).upper()
    return f"<UNTRUSTED_{safe_label}>\n{safe}\n</UNTRUSTED_{safe_label}>"


class RateLimiter:
    """Thread-safe sliding-window rate limiter keyed by (bucket, subject)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, window_seconds: int) -> Tuple[bool, int]:
        """
        Check and consume 1 request slot.
        Returns (allowed, retry_after_seconds).
        """
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= limit:
                retry_after = max(1, int(q[0] + window_seconds - now) + 1)
                return False, retry_after
            q.append(now)
            return True, 0


rate_limiter = RateLimiter()
