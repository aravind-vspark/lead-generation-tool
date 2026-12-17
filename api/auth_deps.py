"""
Shared Authentication & Role-Based Access Dependencies
=====================================================
Used by both api/main.py and api/subscription_routes.py without circular imports.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from datetime import datetime, timedelta
from typing import Dict

import bcrypt
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.app.core.db_paths import USERS_DB_PATH

logger = logging.getLogger(__name__)

security = HTTPBearer()
SECRET_KEY = os.getenv("JWT_SECRET_KEY", "your-secret-key-change-in-production")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 1440  # 24 hours

if SECRET_KEY in {"your-secret-key-change-in-production", "change-this-secret"}:
    logger.warning(
        "SECURITY WARNING: Using default JWT_SECRET_KEY. Set a strong JWT_SECRET_KEY environment variable in production."
    )


def hash_password(password: str) -> str:
    """Hash a password."""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a password against a hash."""
    return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))


def create_access_token(data: dict) -> str:
    """Create JWT access token."""
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def _is_env_admin(email: str) -> bool:
    admin_emails = {
        e.strip().lower()
        for e in (os.getenv("ADMIN_EMAILS") or "").split(",")
        if e.strip()
    }
    return bool(email and email.strip().lower() in admin_emails)


def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)) -> Dict:
    """Validate JWT token and return active user."""
    try:
        token = credentials.credentials
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("user_id")
        if user_id is None:
            raise HTTPException(status_code=401, detail="Invalid authentication credentials")

        conn = sqlite3.connect(USERS_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users WHERE id = ? AND is_active = 1", (user_id,))
        user = cursor.fetchone()
        conn.close()

        if user is None:
            raise HTTPException(status_code=401, detail="User not found")

        user_dict = dict(user)
        if _is_env_admin(user_dict.get("email") or ""):
            user_dict["role"] = "admin"
        else:
            user_dict["role"] = (user_dict.get("role") or "user").lower()
        return user_dict

    except HTTPException:
        raise
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token has expired")
    except Exception:
        raise HTTPException(status_code=401, detail="Could not validate credentials")


def require_admin(current_user: Dict = Depends(get_current_user)) -> Dict:
    """Enforce admin role for platform-wide management endpoints."""
    if (current_user.get("role") or "user").lower() != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required")
    return current_user
