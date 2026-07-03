"""
Lead Reservation & Domain Pool System
=====================================
Prevents duplicate leads across customers and manages sending domains.

Key Features:
1. ICP Collision Detection - Check BEFORE running pipeline
2. Lead Reservation - 30-day lock on verified emails
3. Domain Pool - Assign unique sending domains per customer
4. Pre-flight Check - Validates everything before API calls

Usage:
    from lead_reservation_system import LeadReservationSystem
    
    lrs = LeadReservationSystem()
    
    # BEFORE running pipeline - check if ICP has available leads
    result = lrs.pre_flight_check(customer_id, icp_params)
    if result['can_proceed']:
        # Run pipeline
        leads = run_pipeline(...)
        # Reserve leads after generation
        lrs.reserve_leads(customer_id, leads)
"""

import sqlite3
import hashlib
import json
import logging
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass
from enum import Enum

from backend.app.core import config

logger = logging.getLogger(__name__)


class ReservationStatus(Enum):
    AVAILABLE = "available"
    RESERVED = "reserved"
    EXPIRED = "expired"


class DomainStatus(Enum):
    AVAILABLE = "available"
    ASSIGNED = "assigned"
    WARMING = "warming"
    DISABLED = "disabled"


@dataclass
class ICPParams:
    """ICP Parameters for collision detection"""
    topic: str
    domains: str  # Industries
    locations: str
    titles: str
    company_size: Optional[str] = None
    
    def to_hash(self) -> str:
        """Create unique hash for ICP combination"""
        normalized = f"{self.topic.lower().strip()}|{self.domains.lower().strip()}|{self.locations.lower().strip()}|{self.titles.lower().strip()}"
        return hashlib.sha256(normalized.encode()).hexdigest()[:16]
    
    def to_dict(self) -> Dict:
        return {
            "topic": self.topic,
            "domains": self.domains,
            "locations": self.locations,
            "titles": self.titles,
            "company_size": self.company_size
        }


class LeadReservationSystem:
    """
    Manages lead reservations and domain assignments across customers.
    
    CRITICAL: Call pre_flight_check() BEFORE running any pipeline to avoid
    wasting API credits on duplicate leads.
    """
    
    RESERVATION_DAYS = 30  # Lead lock duration
    
    def __init__(self, db_path: str = None):
        self.db_path = db_path or config.DATABASE_FILE
        self._init_tables()
    
    def _get_connection(self):
        """Get database connection"""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn
    
    def _init_tables(self):
        """Initialize reservation system tables"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            # Lead Reservations - tracks which emails are reserved by which customer
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS lead_reservations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT UNIQUE NOT NULL,
                    customer_id TEXT NOT NULL,
                    company_name TEXT,
                    person_name TEXT,
                    linkedin_url TEXT,
                    icp_hash TEXT,
                    pipeline_source TEXT,
                    reserved_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    expires_at TIMESTAMP NOT NULL,
                    status TEXT DEFAULT 'reserved'
                )
            """)
            
            # ICP Usage Tracking - tracks which ICPs are being used by customers
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS icp_usage (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    icp_hash TEXT NOT NULL,
                    customer_id TEXT NOT NULL,
                    icp_params TEXT NOT NULL,
                    page_offset INTEGER DEFAULT 0,
                    leads_generated INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(icp_hash, customer_id)
                )
            """)
            
            # Domain Pool - available sending domains
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS domain_pool (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    domain TEXT UNIQUE NOT NULL,
                    customer_id TEXT,
                    daily_limit INTEGER DEFAULT 100,
                    emails_sent_today INTEGER DEFAULT 0,
                    last_reset_date DATE,
                    warmup_stage INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'available',
                    assigned_at TIMESTAMP,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            
            # Customer Domain Assignments
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS customer_domains (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    customer_id TEXT UNIQUE NOT NULL,
                    primary_domain TEXT NOT NULL,
                    backup_domains TEXT,
                    assigned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (primary_domain) REFERENCES domain_pool(domain)
                )
            """)
            
            conn.commit()
            logger.info("Lead reservation system tables initialized")
    
    # ==================== PRE-FLIGHT CHECK ====================
    
    def pre_flight_check(self, customer_id: str, icp: ICPParams, num_leads: int = 10) -> Dict:
        """
        CRITICAL: Call this BEFORE running any pipeline.
        
        Checks:
        1. ICP collision with other customers
        2. Available (non-reserved) leads estimate
        3. Recommended page offset
        4. Domain availability
        
        Returns:
            {
                "can_proceed": True/False,
                "reason": "...",
                "icp_collision": True/False,
                "collision_customers": 2,
                "recommended_offset": 50,
                "estimated_available_leads": 100,
                "assigned_domain": "outreach1.domain.com",
                "warnings": [...]
            }
        """
        result = {
            "can_proceed": True,
            "reason": "OK",
            "icp_collision": False,
            "collision_customers": 0,
            "recommended_offset": 0,
            "estimated_available_leads": num_leads * 10,  # Assume 10x availability
            "assigned_domain": None,
            "warnings": []
        }
        
        icp_hash = icp.to_hash()
        
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            # 1. Check ICP collision
            cursor.execute("""
                SELECT customer_id, page_offset, leads_generated 
                FROM icp_usage 
                WHERE icp_hash = ? AND customer_id != ?
                AND last_used_at > datetime('now', '-30 days')
            """, (icp_hash, customer_id))
            
            collisions = cursor.fetchall()
            if collisions:
                result["icp_collision"] = True
                result["collision_customers"] = len(collisions)
                
                # Calculate recommended offset
                max_offset = max(row["page_offset"] + row["leads_generated"] for row in collisions)
                result["recommended_offset"] = max_offset
                
                result["warnings"].append(
                    f"{len(collisions)} other customer(s) using similar ICP. "
                    f"Starting from offset {max_offset} to avoid duplicates."
                )
            
            # 2. Check how many leads with this ICP hash are already reserved
            cursor.execute("""
                SELECT COUNT(*) as reserved_count 
                FROM lead_reservations 
                WHERE icp_hash = ? AND status = 'reserved'
                AND expires_at > datetime('now')
            """, (icp_hash,))
            
            reserved_count = cursor.fetchone()["reserved_count"]
            result["estimated_available_leads"] = max(0, (num_leads * 10) - reserved_count)
            
            if result["estimated_available_leads"] < num_leads:
                result["warnings"].append(
                    f"High reservation rate for this ICP. "
                    f"May need to expand search criteria."
                )
            
            # 3. Get or assign domain
            domain = self._get_customer_domain(cursor, customer_id)
            result["assigned_domain"] = domain
            
            if not domain:
                result["warnings"].append("No sending domain assigned. Will assign on first send.")
            
            # 4. Determine if we can proceed
            if result["estimated_available_leads"] < num_leads // 2:
                result["can_proceed"] = False
                result["reason"] = "Insufficient unique leads available. Please adjust ICP parameters."
            
            # 5. Record ICP usage
            cursor.execute("""
                INSERT INTO icp_usage (icp_hash, customer_id, icp_params, page_offset)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(icp_hash, customer_id) DO UPDATE SET
                    last_used_at = CURRENT_TIMESTAMP,
                    page_offset = ?
            """, (icp_hash, customer_id, json.dumps(icp.to_dict()), 
                  result["recommended_offset"], result["recommended_offset"]))
            
            conn.commit()
        
        return result
    
    def _get_customer_domain(self, cursor, customer_id: str) -> Optional[str]:
        """Get customer's assigned domain"""
        cursor.execute("""
            SELECT primary_domain FROM customer_domains 
            WHERE customer_id = ?
        """, (customer_id,))
        row = cursor.fetchone()
        return row["primary_domain"] if row else None
    
    # ==================== LEAD RESERVATION ====================
    
    def is_email_available(self, email: str, customer_id: str) -> Tuple[bool, Optional[str]]:
        """
        Check if email is available for reservation.
        
        Returns:
            (is_available, reserved_by_customer_id)
        """
        email_lower = email.lower().strip()
        
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            # Clean up expired reservations first
            cursor.execute("""
                UPDATE lead_reservations 
                SET status = 'expired' 
                WHERE expires_at < datetime('now') AND status = 'reserved'
            """)
            
            # Check if email is reserved
            cursor.execute("""
                SELECT customer_id FROM lead_reservations 
                WHERE email = ? AND status = 'reserved'
                AND expires_at > datetime('now')
            """, (email_lower,))
            
            row = cursor.fetchone()
            
            if row:
                if row["customer_id"] == customer_id:
                    return True, customer_id  # Already reserved by same customer
                return False, row["customer_id"]  # Reserved by another customer
            
            return True, None  # Available
    
    def reserve_lead(self, customer_id: str, email: str, company_name: str = None,
                     person_name: str = None, linkedin_url: str = None,
                     icp_hash: str = None, pipeline_source: str = None) -> bool:
        """
        Reserve a single lead for a customer.
        
        Returns:
            True if reserved successfully, False if already reserved by another customer
        """
        is_available, reserved_by = self.is_email_available(email, customer_id)
        
        if not is_available and reserved_by != customer_id:
            logger.warning(f"Email {email} already reserved by customer {reserved_by}")
            return False
        
        email_lower = email.lower().strip()
        expires_at = datetime.now() + timedelta(days=self.RESERVATION_DAYS)
        
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            cursor.execute("""
                INSERT INTO lead_reservations 
                (email, customer_id, company_name, person_name, linkedin_url, icp_hash, pipeline_source, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(email) DO UPDATE SET
                    customer_id = ?,
                    company_name = ?,
                    person_name = ?,
                    linkedin_url = ?,
                    icp_hash = ?,
                    pipeline_source = ?,
                    expires_at = ?,
                    reserved_at = CURRENT_TIMESTAMP,
                    status = 'reserved'
            """, (email_lower, customer_id, company_name, person_name, linkedin_url, 
                  icp_hash, pipeline_source, expires_at,
                  customer_id, company_name, person_name, linkedin_url,
                  icp_hash, pipeline_source, expires_at))
            
            conn.commit()
        
        logger.info(f"Reserved lead {email} for customer {customer_id}")
        return True
    
    def reserve_leads_batch(self, customer_id: str, leads: List[Dict], 
                            icp_hash: str = None, pipeline_source: str = None) -> Dict:
        """
        Reserve multiple leads at once.
        
        Args:
            leads: List of dicts with keys: email, company_name, person_name, linkedin_url
        
        Returns:
            {
                "reserved": [...],  # Successfully reserved leads
                "skipped": [...],   # Leads reserved by other customers
                "reserved_count": 10,
                "skipped_count": 2
            }
        """
        reserved = []
        skipped = []
        
        for lead in leads:
            email = lead.get("email")
            if not email:
                continue
            
            success = self.reserve_lead(
                customer_id=customer_id,
                email=email,
                company_name=lead.get("company_name"),
                person_name=lead.get("person_name") or lead.get("name"),
                linkedin_url=lead.get("linkedin_url"),
                icp_hash=icp_hash,
                pipeline_source=pipeline_source
            )
            
            if success:
                reserved.append(lead)
            else:
                skipped.append(lead)
        
        # Update ICP usage stats
        if icp_hash:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    UPDATE icp_usage 
                    SET leads_generated = leads_generated + ?
                    WHERE icp_hash = ? AND customer_id = ?
                """, (len(reserved), icp_hash, customer_id))
                conn.commit()
        
        return {
            "reserved": reserved,
            "skipped": skipped,
            "reserved_count": len(reserved),
            "skipped_count": len(skipped)
        }
    
    def filter_available_leads(self, customer_id: str, leads: List[Dict]) -> List[Dict]:
        """
        Filter leads to only include those available for this customer.
        Use this BEFORE generating emails to avoid wasting effort.
        
        Args:
            leads: List of lead dicts with 'email' key
            
        Returns:
            List of leads that are available (not reserved by others)
        """
        available = []
        
        for lead in leads:
            email = lead.get("email")
            if not email:
                continue
            
            is_available, _ = self.is_email_available(email, customer_id)
            if is_available:
                available.append(lead)
        
        logger.info(f"Filtered {len(leads)} leads to {len(available)} available for customer {customer_id}")
        return available
    
    def get_customer_reservations(self, customer_id: str, active_only: bool = True) -> List[Dict]:
        """Get all leads reserved by a customer"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            if active_only:
                cursor.execute("""
                    SELECT * FROM lead_reservations 
                    WHERE customer_id = ? AND status = 'reserved'
                    AND expires_at > datetime('now')
                    ORDER BY reserved_at DESC
                """, (customer_id,))
            else:
                cursor.execute("""
                    SELECT * FROM lead_reservations 
                    WHERE customer_id = ?
                    ORDER BY reserved_at DESC
                """, (customer_id,))
            
            rows = cursor.fetchall()
        
        return [dict(row) for row in rows]
    
    # ==================== DOMAIN POOL MANAGEMENT ====================
    
    def add_domain_to_pool(self, domain: str, daily_limit: int = 100, 
                           warmup_stage: int = 0) -> bool:
        """Add a new domain to the pool"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            try:
                cursor.execute("""
                    INSERT INTO domain_pool (domain, daily_limit, warmup_stage, status)
                    VALUES (?, ?, ?, 'available')
                """, (domain, daily_limit, warmup_stage))
                conn.commit()
                logger.info(f"Added domain {domain} to pool")
                return True
            except sqlite3.IntegrityError:
                logger.warning(f"Domain {domain} already exists in pool")
                return False
    
    def assign_domain_to_customer(self, customer_id: str) -> Optional[str]:
        """
        Assign an available domain to a customer.
        
        Returns:
            Assigned domain name or None if no domains available
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            # Check if customer already has a domain
            cursor.execute("""
                SELECT primary_domain FROM customer_domains 
                WHERE customer_id = ?
            """, (customer_id,))
            
            existing = cursor.fetchone()
            if existing:
                return existing["primary_domain"]
            
            # Find available domain (prefer warmed up domains)
            cursor.execute("""
                SELECT domain FROM domain_pool 
                WHERE status = 'available'
                ORDER BY warmup_stage DESC, created_at ASC
                LIMIT 1
            """)
            
            available = cursor.fetchone()
            if not available:
                logger.warning("No available domains in pool")
                return None
            
            domain = available["domain"]
            
            # Assign domain
            cursor.execute("""
                UPDATE domain_pool 
                SET status = 'assigned', customer_id = ?, assigned_at = CURRENT_TIMESTAMP
                WHERE domain = ?
            """, (customer_id, domain))
            
            cursor.execute("""
                INSERT INTO customer_domains (customer_id, primary_domain)
                VALUES (?, ?)
            """, (customer_id, domain))
            
            conn.commit()
            logger.info(f"Assigned domain {domain} to customer {customer_id}")
            return domain
    
    def get_customer_domain(self, customer_id: str) -> Optional[str]:
        """Get the domain assigned to a customer"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            domain = self._get_customer_domain(cursor, customer_id)
            
            if not domain:
                # Auto-assign if not assigned
                return self.assign_domain_to_customer(customer_id)
            
            return domain
    
    def check_domain_daily_limit(self, domain: str) -> Tuple[bool, int]:
        """
        Check if domain has reached daily sending limit.
        
        Returns:
            (can_send, remaining_emails)
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            # Reset counter if new day
            cursor.execute("""
                UPDATE domain_pool 
                SET emails_sent_today = 0, last_reset_date = date('now')
                WHERE domain = ? AND (last_reset_date < date('now') OR last_reset_date IS NULL)
            """, (domain,))
            
            cursor.execute("""
                SELECT daily_limit, emails_sent_today FROM domain_pool 
                WHERE domain = ?
            """, (domain,))
            
            row = cursor.fetchone()
            if not row:
                return False, 0
            
            remaining = row["daily_limit"] - row["emails_sent_today"]
            conn.commit()
            
            return remaining > 0, remaining
    
    def increment_domain_send_count(self, domain: str, count: int = 1):
        """Increment the daily send count for a domain"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE domain_pool 
                SET emails_sent_today = emails_sent_today + ?
                WHERE domain = ?
            """, (count, domain))
            conn.commit()
    
    def get_domain_pool_status(self) -> List[Dict]:
        """Get status of all domains in pool"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT d.*, c.customer_id as assigned_customer
                FROM domain_pool d
                LEFT JOIN customer_domains c ON d.domain = c.primary_domain
                ORDER BY d.status, d.domain
            """)
            rows = cursor.fetchall()
        
        return [dict(row) for row in rows]
    
    # ==================== ICP COLLISION MANAGEMENT ====================
    
    def get_icp_recommendations(self, icp: ICPParams) -> Dict:
        """
        Get recommendations to avoid ICP collision.
        
        Returns suggested modifications to ICP parameters.
        """
        icp_hash = icp.to_hash()
        
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            # Find used locations for similar topic/domain
            cursor.execute("""
                SELECT icp_params FROM icp_usage 
                WHERE icp_hash LIKE ? 
                AND last_used_at > datetime('now', '-30 days')
            """, (icp_hash[:8] + '%',))  # Partial match on topic
            
            used_params = [json.loads(row["icp_params"]) for row in cursor.fetchall()]
        
        used_locations = set()
        used_titles = set()
        
        for params in used_params:
            used_locations.add(params.get("locations", "").lower())
            used_titles.add(params.get("titles", "").lower())
        
        # Suggest alternatives
        all_locations = ["california", "texas", "florida", "new york", "illinois", 
                         "washington", "colorado", "massachusetts", "georgia", "arizona"]
        all_titles = ["ceo", "founder", "vp sales", "vp operations", "coo", 
                      "director of sales", "head of operations", "cto", "cfo"]
        
        available_locations = [loc for loc in all_locations if loc not in used_locations]
        available_titles = [t for t in all_titles if t not in used_titles]
        
        return {
            "current_icp": icp.to_dict(),
            "collision_risk": len(used_params) > 0,
            "used_by_others": len(used_params),
            "recommended_locations": available_locations[:5],
            "recommended_titles": available_titles[:5],
            "suggestion": f"Consider changing location to: {', '.join(available_locations[:3])}" if available_locations else None
        }
    
    # ==================== STATISTICS ====================
    
    def get_reservation_stats(self, customer_id: str = None) -> Dict:
        """Get reservation statistics"""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            if customer_id:
                cursor.execute("""
                    SELECT 
                        COUNT(*) as total_reservations,
                        SUM(CASE WHEN status = 'reserved' AND expires_at > datetime('now') THEN 1 ELSE 0 END) as active_reservations,
                        SUM(CASE WHEN status = 'expired' THEN 1 ELSE 0 END) as expired_reservations
                    FROM lead_reservations
                    WHERE customer_id = ?
                """, (customer_id,))
            else:
                cursor.execute("""
                    SELECT 
                        COUNT(*) as total_reservations,
                        SUM(CASE WHEN status = 'reserved' AND expires_at > datetime('now') THEN 1 ELSE 0 END) as active_reservations,
                        SUM(CASE WHEN status = 'expired' THEN 1 ELSE 0 END) as expired_reservations,
                        COUNT(DISTINCT customer_id) as total_customers
                    FROM lead_reservations
                """)
            
            row = cursor.fetchone()
        
        return dict(row) if row else {}


# ==================== CONVENIENCE FUNCTIONS ====================

_reservation_system = None

def get_reservation_system() -> LeadReservationSystem:
    """Get singleton instance of reservation system"""
    global _reservation_system
    if _reservation_system is None:
        _reservation_system = LeadReservationSystem()
    return _reservation_system


def check_leads_before_pipeline(customer_id: str, icp_params: Dict, num_leads: int = 10) -> Dict:
    """
    Convenience function to check before running pipeline.
    
    Usage:
        result = check_leads_before_pipeline("cust_123", {
            "topic": "Voice AI",
            "domains": "Real Estate",
            "locations": "California",
            "titles": "CEO, VP Sales"
        }, num_leads=20)
        
        if result["can_proceed"]:
            # Run pipeline with result["recommended_offset"]
            ...
        else:
            # Show error to user
            print(result["reason"])
    """
    lrs = get_reservation_system()
    
    icp = ICPParams(
        topic=icp_params.get("topic", ""),
        domains=icp_params.get("domains", ""),
        locations=icp_params.get("locations", ""),
        titles=icp_params.get("titles", ""),
        company_size=icp_params.get("company_size")
    )
    
    return lrs.pre_flight_check(customer_id, icp, num_leads)


def reserve_leads_after_pipeline(customer_id: str, leads: List[Dict], 
                                  icp_params: Dict = None, pipeline_source: str = None) -> Dict:
    """
    Convenience function to reserve leads after pipeline completion.
    
    Usage:
        result = reserve_leads_after_pipeline("cust_123", verified_leads, 
                                               icp_params, "pipeline1")
        print(f"Reserved: {result['reserved_count']}, Skipped: {result['skipped_count']}")
    """
    lrs = get_reservation_system()
    
    icp_hash = None
    if icp_params:
        icp = ICPParams(
            topic=icp_params.get("topic", ""),
            domains=icp_params.get("domains", ""),
            locations=icp_params.get("locations", ""),
            titles=icp_params.get("titles", "")
        )
        icp_hash = icp.to_hash()
    
    return lrs.reserve_leads_batch(customer_id, leads, icp_hash, pipeline_source)


def get_customer_sending_domain(customer_id: str) -> Optional[str]:
    """Get or assign a sending domain for customer"""
    lrs = get_reservation_system()
    return lrs.get_customer_domain(customer_id)


# ==================== INITIALIZATION ====================

def init_domain_pool(domains: List[str] = None):
    """
    Initialize domain pool with pre-warmed domains.
    
    Call this once during setup to add your sending domains.
    """
    lrs = get_reservation_system()
    
    if domains is None:
        # Default domains - replace with your actual domains
        domains = [
            "outreach1.yourdomain.com",
            "outreach2.yourdomain.com", 
            "outreach3.yourdomain.com",
            "outreach4.yourdomain.com",
            "outreach5.yourdomain.com",
        ]
    
    for domain in domains:
        lrs.add_domain_to_pool(domain, daily_limit=100, warmup_stage=1)
    
    logger.info(f"Initialized domain pool with {len(domains)} domains")


if __name__ == "__main__":
    # Test the system
    logging.basicConfig(level=logging.INFO)
    
    print("=" * 60)
    print("LEAD RESERVATION SYSTEM TEST")
    print("=" * 60)
    
    lrs = LeadReservationSystem()
    
    # Initialize domain pool
    init_domain_pool()
    
    # Test ICP parameters
    icp = ICPParams(
        topic="Voice AI for customer service",
        domains="Real Estate",
        locations="California",
        titles="CEO, VP Sales"
    )
    
    # Test pre-flight check
    print("\n1. Pre-flight check for Customer A:")
    result = lrs.pre_flight_check("customer_a", icp, num_leads=10)
    print(f"   Can proceed: {result['can_proceed']}")
    print(f"   Recommended offset: {result['recommended_offset']}")
    print(f"   Assigned domain: {result['assigned_domain']}")
    print(f"   Warnings: {result['warnings']}")
    
    # Test pre-flight check for Customer B (same ICP)
    print("\n2. Pre-flight check for Customer B (same ICP):")
    result = lrs.pre_flight_check("customer_b", icp, num_leads=10)
    print(f"   Can proceed: {result['can_proceed']}")
    print(f"   ICP collision: {result['icp_collision']}")
    print(f"   Recommended offset: {result['recommended_offset']}")
    print(f"   Warnings: {result['warnings']}")
    
    # Test lead reservation
    print("\n3. Reserve leads for Customer A:")
    test_leads = [
        {"email": "john@company1.com", "person_name": "John Doe", "company_name": "Company 1"},
        {"email": "jane@company2.com", "person_name": "Jane Smith", "company_name": "Company 2"},
    ]
    result = lrs.reserve_leads_batch("customer_a", test_leads, icp.to_hash(), "pipeline1")
    print(f"   Reserved: {result['reserved_count']}")
    print(f"   Skipped: {result['skipped_count']}")
    
    # Test email availability for Customer B
    print("\n4. Check email availability for Customer B:")
    is_available, reserved_by = lrs.is_email_available("john@company1.com", "customer_b")
    print(f"   john@company1.com available: {is_available} (reserved by: {reserved_by})")
    
    # Get recommendations
    print("\n5. Get ICP recommendations:")
    recommendations = lrs.get_icp_recommendations(icp)
    print(f"   Collision risk: {recommendations['collision_risk']}")
    print(f"   Recommended locations: {recommendations['recommended_locations'][:3]}")
    
    print("\n" + "=" * 60)
    print("TEST COMPLETE")
    print("=" * 60)
