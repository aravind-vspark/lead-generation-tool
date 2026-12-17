"""
Subscription and Tier Management API Endpoints
Handles subscription selection, payment processing (mock), and tier enforcement
"""

from fastapi import APIRouter, HTTPException, Depends, status, Body
from pydantic import BaseModel
from datetime import datetime
import logging
import sys
import os
import json

# Add parent directory to path to import subscription_manager
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import subscription_manager
from auth_deps import get_current_user, require_admin

router = APIRouter()
logger = logging.getLogger(__name__)


def _assert_user_or_admin(target_user_id: int, current_user: dict) -> None:
    if int(target_user_id) != int(current_user["id"]) and (current_user.get("role") or "user") != "admin":
        raise HTTPException(status_code=403, detail="Not authorized to access or modify another user's subscription")


# ==================== UTILITY FUNCTIONS ====================

def make_json_serializable(obj):
    """Convert non-serializable objects to JSON-compatible format"""
    if isinstance(obj, dict):
        return {k: make_json_serializable(v) for k, v in obj.items()}
    elif isinstance(obj, (list, tuple)):
        return [make_json_serializable(item) for item in obj]
    elif isinstance(obj, datetime):
        return obj.isoformat()
    else:
        return obj


# ==================== DATA MODELS ====================

class SubscriptionRequest(BaseModel):
    """User subscription selection"""
    user_id: int
    subscription_tier: str
    card_last_four: str = "4242"
    cardholder_name: str


class PaymentData(BaseModel):
    """Mock payment data"""
    subscription_tier: str
    card_last_four: str
    cardholder_name: str


class UpgradeRequest(BaseModel):
    """Upgrade request"""
    user_id: int
    new_tier: str


# ==================== SUBSCRIPTION ENDPOINTS ====================

@router.post("/subscribe")
async def subscribe(
    user_id: int,
    subscription_tier: str,
    background_tasks=None,
    current_user: dict = Depends(get_current_user),
):
    """Create new subscription for user."""
    _assert_user_or_admin(user_id, current_user)
    try:
        logger.info(f"📝 Creating subscription for user {user_id}: {subscription_tier}")
        
        # Validate tier
        if subscription_tier not in ["starter", "alpha", "beta", "premium"]:
            raise HTTPException(status_code=400, detail="Invalid subscription tier")
        
        # Create subscription
        sub_data = subscription_manager.create_subscription(user_id, subscription_tier)
        sub_data = make_json_serializable(sub_data)
        
        return {
            "status": "success",
            "message": f"Welcome to {subscription_tier.upper()} tier!",
            "subscription": sub_data,
            "price": subscription_manager.TIER_CONFIG[subscription_tier]["price"],
            "features": subscription_manager.TIER_CONFIG[subscription_tier]["features"]
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Subscription creation failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/subscription/status")
async def get_subscription_status(
    user_id: int,
    current_user: dict = Depends(get_current_user),
):
    """Get user's current subscription status."""
    _assert_user_or_admin(user_id, current_user)
    try:
        sub = subscription_manager.get_subscription_status(user_id)
        if not sub:
            raise HTTPException(status_code=404, detail="Subscription not found")
        return {"status": "success", "subscription": sub}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Failed to fetch subscription: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/subscription/upgrade")
async def upgrade_subscription(
    request: UpgradeRequest = Body(...),
    current_user: dict = Depends(get_current_user),
):
    """Upgrade or downgrade user subscription to new tier."""
    _assert_user_or_admin(request.user_id, current_user)
    try:
        user_id = request.user_id
        new_tier = request.new_tier
        logger.info(f"🔄 Changing user {user_id} subscription to {new_tier}")
        if new_tier not in ["starter", "alpha", "beta", "premium"]:
            raise HTTPException(status_code=400, detail="Invalid tier")
        sub = subscription_manager.upgrade_subscription(user_id, new_tier)
        sub = make_json_serializable(sub)
        return {
            "status": "success",
            "message": f"Successfully changed to {new_tier.upper()} tier!",
            "subscription": sub
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Subscription change failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/subscription/cancel")
async def cancel_subscription(
    user_id: int,
    current_user: dict = Depends(get_current_user),
):
    """Cancel user subscription."""
    _assert_user_or_admin(user_id, current_user)
    try:
        logger.info(f"❌ Cancelling subscription for user {user_id}")
        subscription_manager.cancel_subscription(user_id)
        return {"status": "success", "message": "Subscription cancelled"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Cancellation failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/tiers")
async def get_tier_config():
    """Get all available tiers and their configuration"""
    return {
        "status": "success",
        "tiers": subscription_manager.TIER_CONFIG
    }


@router.get("/subscription/usage")
async def get_usage(
    user_id: int,
    current_user: dict = Depends(get_current_user),
):
    """Get user's current month usage."""
    _assert_user_or_admin(user_id, current_user)
    try:
        sub = subscription_manager.get_subscription_status(user_id)
        
        if not sub:
            raise HTTPException(status_code=404, detail="Subscription not found")
        
        return {
            "status": "success",
            "tier": sub["tier"],
            "emails_used": sub["emails_used"],
            "emails_remaining": sub["emails_remaining"],
            "monthly_limit": sub["monthly_email_limit"],
            "usage_percentage": round((sub["emails_used"] / max(1, sub["monthly_email_limit"])) * 100, 1)
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Failed to fetch usage: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/subscription/check-access")
async def check_pipeline_access(
    user_id: int,
    pipeline_number: int,
    current_user: dict = Depends(get_current_user),
):
    """Check if user has access to specific pipeline."""
    _assert_user_or_admin(user_id, current_user)
    try:
        has_access = subscription_manager.check_tier_access(user_id, pipeline_number)
        
        if not has_access:
            sub = subscription_manager.get_subscription_status(user_id)
            tier = sub["tier"] if sub else "none"
            return {
                "status": "forbidden",
                "has_access": False,
                "message": f"Pipeline {pipeline_number} requires {('BETA' if pipeline_number == 3 else 'ALPHA')} tier or higher",
                "current_tier": tier,
                "upgrade_available": tier != "beta"
            }
        
        return {
            "status": "success",
            "has_access": True
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Access check failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ==================== PROTECTED ENDPOINT: RUN PIPELINES WITH TIER ENFORCEMENT ====================

@router.post("/dual-pipeline-with-tier")
async def run_dual_pipeline_with_tier(
    user_id: int,
    inputs: dict,
    current_user: dict = Depends(get_current_user),
):
    """Run pipelines based on subscription tier."""
    _assert_user_or_admin(user_id, current_user)
    try:
        # Check subscription
        sub = subscription_manager.get_subscription_status(user_id)
        
        if not sub or sub["status"] != "active":
            raise HTTPException(
                status_code=402,
                detail="Invalid or expired subscription"
            )
        
        # Check email quota
        if not subscription_manager.check_email_quota(user_id, 100):  # Min estimate
            raise HTTPException(
                status_code=429,
                detail="Monthly email quota exceeded"
            )
        
        logger.info(f"🚀 Running {sub['tier'].upper()} tier pipelines for user {user_id}")
        
        from orchestrator import orchestrator
        result = await orchestrator.run_triple_pipeline(user_id, inputs)
        
        total_leads = result.get("total_leads", 0)
        subscription_manager.track_email_usage(user_id, total_leads)
        
        result["subscription_tier"] = sub["tier"]
        result["subscription_info"] = {
            "emails_used": sub["emails_used"] + total_leads,
            "emails_remaining": sub["emails_remaining"] - total_leads,
            "monthly_limit": sub["monthly_email_limit"]
        }
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Pipeline execution failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ==================== BILLING & INVOICE ENDPOINTS ====================

@router.get("/billing/invoices")
async def get_invoices(
    user_id: int,
    current_user: dict = Depends(get_current_user),
):
    """Get user's billing invoices."""
    _assert_user_or_admin(user_id, current_user)
    try:
        from backend.app.core import database
        conn = database.get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, plan_tier, amount_usd, billing_date, status, transaction_id
            FROM billing_records
            WHERE user_id = ?
            ORDER BY billing_date DESC
        """, (user_id,))
        invoices = [dict(row) for row in cursor.fetchall()]
        return {"status": "success", "invoices": invoices}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Failed to fetch invoices: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/billing/upcoming")
async def get_upcoming_charges(
    user_id: int,
    current_user: dict = Depends(get_current_user),
):
    """Get upcoming billing charges."""
    _assert_user_or_admin(user_id, current_user)
    try:
        sub = subscription_manager.get_subscription_status(user_id)
        if not sub:
            raise HTTPException(status_code=404, detail="Subscription not found")
        tier_config = subscription_manager.TIER_CONFIG[sub["tier"]]
        return {
            "status": "success",
            "upcoming_charge": {
                "amount": tier_config["price"],
                "currency": "USD",
                "next_billing_date": sub["renews_at"],
                "plan": sub["tier"].upper()
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Failed to fetch upcoming charges: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ==================== ADMIN/DEBUG ENDPOINTS ====================

@router.get("/admin/tiers")
async def admin_get_tiers(admin_user: dict = Depends(require_admin)):
    """Get all tier configurations (admin only)."""
    return {
        "status": "success",
        "tiers": subscription_manager.TIER_CONFIG
    }


@router.post("/admin/reset-user-quota")
async def admin_reset_quota(
    user_id: int,
    admin_user: dict = Depends(require_admin),
):
    """Reset user's monthly quota (admin only)."""
    try:
        from backend.app.core import database
        current_month = datetime.now().strftime("%Y-%m")
        with database.get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE subscription_usage
                SET emails_used = 0
                WHERE user_id = ? AND month = ?
            """, (user_id, current_month))
            conn.commit()
        logger.info(f"✅ Reset quota for user {user_id} by admin {admin_user.get('email')}")
        return {"status": "success", "message": f"Quota reset for user {user_id}"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Failed to reset quota: {e}")
        raise HTTPException(status_code=500, detail=str(e))
