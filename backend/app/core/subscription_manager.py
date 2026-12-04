"""
Subscription Management Module
Handles user subscriptions, tiers, billing, and usage tracking
"""

import sqlite3
import json
import logging
from datetime import datetime, timedelta
from typing import Dict, Optional, List
from enum import Enum

from backend.app.core import config
from backend.app.core.db_paths import USERS_DB_PATH

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class SubscriptionTier(str, Enum):
    """Available subscription tiers"""
    STARTER = "starter"
    ALPHA = "alpha"
    BETA = "beta"


class SubscriptionStatus(str, Enum):
    """Subscription status"""
    ACTIVE = "active"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    SUSPENDED = "suspended"


TIER_CONFIG = {
    "starter": {
        "name": "STARTER TRIAL",
        "price": 0,
        "monthly_email_limit": 50,
        "daily_batch_size": 15,
        "pipelines_enabled": [1, 2],
        "features": {
            "pipeline_1": True,
            "pipeline_2": True,
            "pipeline_3": False,
            "advanced_analytics": False,
            "priority_support": False,
            "lead_prioritization": True
        }
    },
    "alpha": {
        "name": "ALPHA TIER",
        "price": 799,
        "monthly_email_limit": 1500,
        "daily_batch_size": 50,
        "pipelines_enabled": [1, 2],
        "features": {
            "pipeline_1": True,
            "pipeline_2": True,
            "pipeline_3": False,
            "advanced_analytics": False,
            "priority_support": False,
            "lead_prioritization": False
        }
    },
    "beta": {
        "name": "BETA TIER",
        "price": 999,
        "monthly_email_limit": 3000,
        "daily_batch_size": 100,
        "pipelines_enabled": [1, 2, 3],
        "features": {
            "pipeline_1": True,
            "pipeline_2": True,
            "pipeline_3": True,
            "advanced_analytics": True,
            "priority_support": True,
            "lead_prioritization": True
        }
    }
}


def get_db_connection():
    """Get database connection"""
    conn = sqlite3.connect(config.DATABASE_FILE)
    conn.row_factory = sqlite3.Row
    return conn


def _sync_user_subscription_tier(user_id: int, tier: str):
    """Keep the auth user row in sync with the billing subscription tier."""
    try:
        with sqlite3.connect(USERS_DB_PATH) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET subscription_tier = ? WHERE id = ?",
                (tier, user_id)
            )
            conn.commit()
    except sqlite3.Error as exc:
        logger.warning(f"Could not sync subscription tier to users.db for user {user_id}: {exc}")


def _upsert_monthly_usage(cursor: sqlite3.Cursor, user_id: int, tier: str):
    """Create or update this month's usage row without resetting used credits."""
    current_month = datetime.now().strftime("%Y-%m")
    emails_limit = TIER_CONFIG[tier]["monthly_email_limit"]

    cursor.execute(
        "SELECT id FROM subscription_usage WHERE user_id = ? AND month = ?",
        (user_id, current_month)
    )
    existing_usage = cursor.fetchone()

    if existing_usage:
        cursor.execute("""
            UPDATE subscription_usage
            SET emails_limit = ?
            WHERE user_id = ? AND month = ?
        """, (emails_limit, user_id, current_month))
    else:
        cursor.execute("""
            INSERT INTO subscription_usage (user_id, month, emails_limit)
            VALUES (?, ?, ?)
        """, (user_id, current_month, emails_limit))


def init_subscription_db():
    """Initialize subscription-related tables"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # Users subscriptions table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users_subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER UNIQUE NOT NULL,
                subscription_tier VARCHAR(20) NOT NULL,
                subscription_status VARCHAR(20) DEFAULT 'active',
                monthly_email_limit INTEGER NOT NULL,
                emails_used_this_month INTEGER DEFAULT 0,
                pipeline_1_enabled BOOLEAN DEFAULT 1,
                pipeline_2_enabled BOOLEAN DEFAULT 1,
                pipeline_3_enabled BOOLEAN DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                expires_at TIMESTAMP,
                renews_at TIMESTAMP,
                billing_status VARCHAR(20) DEFAULT 'active',
                FOREIGN KEY (user_id) REFERENCES users (id)
            )
        """)
        
        # Subscription usage tracking
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS subscription_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                month VARCHAR(7) NOT NULL,
                emails_used INTEGER DEFAULT 0,
                emails_limit INTEGER NOT NULL,
                leads_generated INTEGER DEFAULT 0,
                api_calls INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, month),
                FOREIGN KEY (user_id) REFERENCES users (id)
            )
        """)
        
        # Billing records (mock for now)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS billing_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                subscription_id INTEGER,
                plan_tier VARCHAR(20) NOT NULL,
                amount_usd DECIMAL(10, 2) NOT NULL,
                billing_date DATE NOT NULL,
                status VARCHAR(20) DEFAULT 'completed',
                payment_method VARCHAR(50),
                transaction_id VARCHAR(100),
                invoice_url VARCHAR(500),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (id),
                FOREIGN KEY (subscription_id) REFERENCES users_subscriptions (id)
            )
        """)
        
        # Try to enhance leads table with pipeline and intent tracking
        # These will only be added if the leads table exists
        try:
            cursor.execute("PRAGMA table_info(leads)")
            leads_table_exists = cursor.fetchone() is not None
            
            if leads_table_exists:
                # Check if columns exist before adding them
                cursor.execute("PRAGMA table_info(leads)")
                columns = {row[1] for row in cursor.fetchall()}
                
                if 'pipeline_number' not in columns:
                    cursor.execute("ALTER TABLE leads ADD COLUMN pipeline_number INTEGER DEFAULT 1")
                if 'intent_score' not in columns:
                    cursor.execute("ALTER TABLE leads ADD COLUMN intent_score FLOAT DEFAULT 0.0")
                if 'linkedin_post_url' not in columns:
                    cursor.execute("ALTER TABLE leads ADD COLUMN linkedin_post_url VARCHAR(500)")
                if 'linkedin_engagement_metrics' not in columns:
                    cursor.execute("ALTER TABLE leads ADD COLUMN linkedin_engagement_metrics TEXT")
                if 'source_type' not in columns:
                    cursor.execute("ALTER TABLE leads ADD COLUMN source_type VARCHAR(50)")
                if 'priority_level' not in columns:
                    cursor.execute("ALTER TABLE leads ADD COLUMN priority_level VARCHAR(20)")
        except Exception as e:
            logger.warning(f"Could not alter leads table (it may not exist yet): {e}")
        
        # Try to enhance email_queue with priority
        try:
            cursor.execute("PRAGMA table_info(email_queue)")
            queue_table_exists = cursor.fetchone() is not None
            
            if queue_table_exists:
                cursor.execute("PRAGMA table_info(email_queue)")
                columns = {row[1] for row in cursor.fetchall()}
                
                if 'priority_score' not in columns:
                    cursor.execute("ALTER TABLE email_queue ADD COLUMN priority_score INTEGER DEFAULT 100")
                if 'personalization_type' not in columns:
                    cursor.execute("ALTER TABLE email_queue ADD COLUMN personalization_type VARCHAR(50)")
                if 'linkedin_context' not in columns:
                    cursor.execute("ALTER TABLE email_queue ADD COLUMN linkedin_context TEXT")
                if 'user_id' not in columns:
                    cursor.execute("ALTER TABLE email_queue ADD COLUMN user_id INTEGER")
        except Exception as e:
            logger.warning(f"Could not alter email_queue table (it may not exist yet): {e}")
        
        conn.commit()
    
    logger.info("✅ Subscription database initialized successfully")


def create_subscription(user_id: int, tier: str) -> Dict:
    """Create new subscription for user"""
    if tier not in TIER_CONFIG:
        raise ValueError(f"Invalid tier: {tier}")
    
    config_data = TIER_CONFIG[tier]
    
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # Check if user already has a subscription
        cursor.execute(
            "SELECT id, subscription_tier FROM users_subscriptions WHERE user_id = ?",
            (user_id,)
        )
        existing = cursor.fetchone()
        should_create_billing_record = (
            not existing or existing["subscription_tier"] != tier
        )
        
        if existing:
            # Update existing subscription
            cursor.execute("""
                UPDATE users_subscriptions SET
                    subscription_tier = ?, subscription_status = ?,
                    monthly_email_limit = ?,
                    pipeline_1_enabled = 1, pipeline_2_enabled = 1,
                    pipeline_3_enabled = ?,
                    expires_at = ?, renews_at = ?
                WHERE user_id = ?
            """, (
                tier, "active",
                config_data["monthly_email_limit"],
                1 if tier == "beta" else 0,
                datetime.now() + timedelta(days=30),
                datetime.now() + timedelta(days=30),
                user_id
            ))
            subscription_id = existing[0]
        else:
            # Create new subscription
            cursor.execute("""
                INSERT INTO users_subscriptions (
                    user_id, subscription_tier, subscription_status,
                    monthly_email_limit, pipeline_1_enabled, 
                    pipeline_2_enabled, pipeline_3_enabled,
                    expires_at, renews_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                user_id,
                tier,
                "active",
                config_data["monthly_email_limit"],
                1,  # P1 always enabled
                1,  # P2 always enabled
                1 if tier == "beta" else 0,  # P3 only for beta
                datetime.now() + timedelta(days=30),
                datetime.now() + timedelta(days=30)
            ))
            subscription_id = cursor.lastrowid
        
        # Initialize or update monthly usage without resetting credits already used.
        _upsert_monthly_usage(cursor, user_id, tier)
        
        # Create mock billing record only for a first subscription or tier change.
        if should_create_billing_record:
            cursor.execute("""
                INSERT INTO billing_records (
                    user_id, subscription_id, plan_tier, amount_usd,
                    billing_date, status, payment_method, transaction_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                user_id,
                subscription_id,
                tier,
                config_data["price"],
                datetime.now().date(),
                "completed",
                "visa_****_****",
                f"txn_{user_id}_{int(datetime.now().timestamp())}"
            ))
        
        conn.commit()
    
    logger.info(f"✅ Subscription created for user {user_id}: {tier}")
    _sync_user_subscription_tier(user_id, tier)
    return get_subscription_status(user_id)


def get_subscription_status(user_id: int) -> Dict:
    """Get user's current subscription status"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        cursor.execute("""
            SELECT * FROM users_subscriptions WHERE user_id = ?
        """, (user_id,))
        
        sub = cursor.fetchone()
        
        if not sub:
            return None
        
        # Get current usage
        current_month = datetime.now().strftime("%Y-%m")
        cursor.execute("""
            SELECT * FROM subscription_usage 
            WHERE user_id = ? AND month = ?
        """, (user_id, current_month))
        
        usage = cursor.fetchone()
        
        tier = sub["subscription_tier"]
        config_data = TIER_CONFIG[tier]
        
        # Convert datetime objects to strings for JSON serialization
        created_at = sub["created_at"] if isinstance(sub["created_at"], str) else str(sub["created_at"])
        expires_at = sub["expires_at"] if isinstance(sub["expires_at"], str) else str(sub["expires_at"])
        renews_at = sub["renews_at"] if isinstance(sub["renews_at"], str) else str(sub["renews_at"])
        
        return {
            "subscription_id": sub["id"],
            "user_id": user_id,
            "tier": tier,
            "status": sub["subscription_status"],
            "tier_config": config_data,
            "created_at": created_at,
            "expires_at": expires_at,
            "renews_at": renews_at,
            "monthly_email_limit": sub["monthly_email_limit"],
            "emails_used": usage["emails_used"] if usage else 0,
            "emails_remaining": sub["monthly_email_limit"] - (usage["emails_used"] if usage else 0),
            "pipeline_1_enabled": sub["pipeline_1_enabled"],
            "pipeline_2_enabled": sub["pipeline_2_enabled"],
            "pipeline_3_enabled": sub["pipeline_3_enabled"],
            "features": config_data["features"]
        }


def check_tier_access(user_id: int, pipeline_num: int) -> bool:
    """Check if user has access to a specific pipeline"""
    sub = get_subscription_status(user_id)
    
    if not sub or sub["status"] != "active":
        return False
    
    if pipeline_num == 1:
        return sub["pipeline_1_enabled"]
    elif pipeline_num == 2:
        return sub["pipeline_2_enabled"]
    elif pipeline_num == 3:
        return sub["pipeline_3_enabled"]
    
    return False


def check_email_quota(user_id: int, emails_to_send: int) -> bool:
    """Check if user has email quota available"""
    sub = get_subscription_status(user_id)
    
    if not sub:
        return False
    
    return sub["emails_remaining"] >= emails_to_send


def track_email_usage(user_id: int, emails_sent: int):
    """Track email usage for billing"""
    current_month = datetime.now().strftime("%Y-%m")
    
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        cursor.execute("""
            UPDATE subscription_usage
            SET emails_used = emails_used + ?
            WHERE user_id = ? AND month = ?
        """, (emails_sent, user_id, current_month))
        
        conn.commit()
    
    logger.info(f"📊 Tracked {emails_sent} emails for user {user_id}")


def get_tier_limits(tier: str) -> Dict:
    """Get configuration for a tier"""
    if tier not in TIER_CONFIG:
        raise ValueError(f"Invalid tier: {tier}")
    
    return TIER_CONFIG[tier]


def upgrade_subscription(user_id: int, new_tier: str) -> Dict:
    """Upgrade user subscription to new tier"""
    if new_tier not in TIER_CONFIG:
        raise ValueError(f"Invalid tier: {new_tier}")
    
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        config_data = TIER_CONFIG[new_tier]
        
        cursor.execute("""
            UPDATE users_subscriptions
            SET subscription_tier = ?,
                monthly_email_limit = ?,
                pipeline_3_enabled = ?,
                expires_at = ?,
                renews_at = ?
            WHERE user_id = ?
        """, (
            new_tier,
            config_data["monthly_email_limit"],
            1 if new_tier == "beta" else 0,
            datetime.now() + timedelta(days=30),
            datetime.now() + timedelta(days=30),
            user_id
        ))
        
        # Create upgrade billing record
        cursor.execute("""
            INSERT INTO billing_records (
                user_id, plan_tier, amount_usd,
                billing_date, status, payment_method, transaction_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            user_id,
            new_tier,
            config_data["price"],
            datetime.now().date(),
            "completed",
            "visa_****_****",
            f"txn_upgrade_{user_id}_{int(datetime.now().timestamp())}"
        ))
        
        # Update or initialize this month's usage limit without resetting credits used.
        _upsert_monthly_usage(cursor, user_id, new_tier)
        
        conn.commit()
    
    logger.info(f"✅ Upgraded user {user_id} to {new_tier}")
    _sync_user_subscription_tier(user_id, new_tier)
    return get_subscription_status(user_id)


def cancel_subscription(user_id: int) -> bool:
    """Cancel user subscription"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        cursor.execute("""
            UPDATE users_subscriptions
            SET subscription_status = ?,
                billing_status = ?
            WHERE user_id = ?
        """, ("cancelled", "cancelled", user_id))
        
        conn.commit()
    
    logger.info(f"❌ Cancelled subscription for user {user_id}")
    return True


def is_subscription_valid(user_id: int) -> bool:
    """Check if user has valid active subscription"""
    sub = get_subscription_status(user_id)
    
    if not sub:
        return False
    
    if sub["status"] != "active":
        return False
    
    # Check expiration
    if sub["expires_at"]:
        expires = datetime.fromisoformat(sub["expires_at"])
        if datetime.now() > expires:
            return False
    
    return True


if __name__ == "__main__":
    init_subscription_db()
