import sqlite3
import json
import logging
from typing import List, Dict, Optional

from backend.app.core.data_models import LeadProfile
from backend.app.core import config

def get_db_connection():
    """Establishes a connection to the SQLite database."""
    conn = sqlite3.connect(config.DATABASE_FILE)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    """Initializes the database and creates all necessary tables."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # Main leads table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_name TEXT NOT NULL,
                status TEXT NOT NULL,
                pipeline_source TEXT,
                lead_data TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Email queue table for batch sending (Pipeline 2)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS email_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lead_id INTEGER,
                email_subject TEXT,
                email_body TEXT,
                recipient_email TEXT NOT NULL,
                scheduled_date DATE,
                batch_number INTEGER,
                status TEXT DEFAULT 'queued',
                sent_at TIMESTAMP,
                opened_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (lead_id) REFERENCES leads (id)
            )
        """)
        
        # Batch schedule tracking
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS batch_schedule (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_number INTEGER,
                scheduled_date DATE,
                total_emails INTEGER,
                sent_count INTEGER DEFAULT 0,
                status TEXT DEFAULT 'scheduled',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                sent_at TIMESTAMP
            )
        """)
        
        conn.commit()
    logging.info("Database initialized successfully.")

def add_leads(leads: List[Dict]):
    """Adds a batch of verified leads to the database."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        for lead_data in leads:
            company_name = lead_data.get("company", {}).get("name", "Unknown Company")
            
            # Create a LeadProfile instance to standardize the data
            lead_profile = LeadProfile(
                company_name=company_name,
                website=lead_data.get("company", {}).get("domain"),
                decision_maker={
                    "name": lead_data.get("name"),
                    "title": lead_data.get("title"),
                    "linkedin_url": lead_data.get("linkedin_url"),
                    "email": lead_data.get("email")
                },
                status="verified"
            )
            
            cursor.execute(
                "INSERT INTO leads (company_name, status, lead_data) VALUES (?, ?, ?)",
                (company_name, "verified", lead_profile.model_dump_json())
            )
        conn.commit()
    logging.info(f"Successfully added {len(leads)} new leads to the database.")

def get_leads_by_status(status: str) -> List[LeadProfile]:
    """Retrieves all leads from the database with a given status."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, lead_data FROM leads WHERE status = ?", (status,))
        rows = cursor.fetchall()
        
        leads = []
        for row in rows:
            lead = LeadProfile.model_validate_json(row['lead_data'])
            lead.id = row['id']
            leads.append(lead)
            
    logging.info(f"Found {len(leads)} leads with status '{status}'.")
    return leads

def get_all_company_names() -> List[str]:
    """Retrieves all unique company names from the database to use in exclusion lists."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT DISTINCT company_name FROM leads")
        rows = cursor.fetchall()
    names = [row['company_name'] for row in rows]
    logging.info(f"Found {len(names)} unique company names in the database for exclusion.")
    return names

def update_lead(lead: LeadProfile):
    """Updates a lead's data and status in the database using its ID."""
    if not lead.id:
        logging.error("Cannot update lead without an ID.")
        return
        
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE leads
            SET status = ?, lead_data = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (lead.status, lead.model_dump_json(), lead.id)
        )
        conn.commit()
    logging.info(f"Successfully updated lead ID {lead.id} with status '{lead.status}'.")

def get_all_leads() -> List[LeadProfile]:
    """Get all leads from the database."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM leads ORDER BY created_at DESC')
    rows = cursor.fetchall()
    conn.close()
    
    leads = []
    for row in rows:
        try:
            lead = LeadProfile.model_validate_json(row['lead_data'])
            lead.id = row['id']
            leads.append(lead)
        except Exception as e:
            logging.error(f"Failed to parse lead {row['id']}: {e}")
    
    logging.info(f"Retrieved {len(leads)} total leads from database.")
    return leads


# ==================== EMAIL QUEUE MANAGEMENT ====================

def queue_email_for_sending(lead_id: int, subject: str, body: str, recipient_email: str, scheduled_date: str, batch_number: int):
    """Add email to queue for batch sending"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO email_queue 
            (lead_id, email_subject, email_body, recipient_email, scheduled_date, batch_number, status)
            VALUES (?, ?, ?, ?, ?, ?, 'queued')
        """, (lead_id, subject, body, recipient_email, scheduled_date, batch_number))
        conn.commit()
    logging.info(f"Queued email for lead {lead_id}, batch {batch_number}")


def get_queued_emails_for_date(scheduled_date: str) -> List[Dict]:
    """Get all emails scheduled for a specific date"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT * FROM email_queue 
            WHERE scheduled_date = ? AND status = 'queued'
            ORDER BY batch_number
        """, (scheduled_date,))
        rows = cursor.fetchall()
    
    emails = [dict(row) for row in rows]
    logging.info(f"Retrieved {len(emails)} emails scheduled for {scheduled_date}")
    return emails


def mark_email_as_sent(email_id: int):
    """Mark email as sent in queue"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE email_queue 
            SET status = 'sent', sent_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (email_id,))
        conn.commit()
    logging.info(f"Marked email {email_id} as sent")


def get_batch_schedule(start_date: str, end_date: str) -> List[Dict]:
    """Get batch schedule for date range"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT * FROM batch_schedule 
            WHERE scheduled_date BETWEEN ? AND ?
            ORDER BY scheduled_date
        """, (start_date, end_date))
        rows = cursor.fetchall()
    
    schedule = [dict(row) for row in rows]
    return schedule


def create_batch_schedule(batch_number: int, scheduled_date: str, total_emails: int):
    """Create a batch schedule entry"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO batch_schedule 
            (batch_number, scheduled_date, total_emails, status)
            VALUES (?, ?, ?, 'scheduled')
        """, (batch_number, scheduled_date, total_emails))
        conn.commit()
    logging.info(f"Created batch schedule: {batch_number} on {scheduled_date} with {total_emails} emails")


def get_leads_by_pipeline_source(source: str) -> List[LeadProfile]:
    """Get leads filtered by pipeline source (pipeline1 or pipeline2)"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, lead_data FROM leads 
            WHERE pipeline_source = ?
            ORDER BY created_at DESC
        """, (source,))
        rows = cursor.fetchall()
        
        leads = []
        for row in rows:
            lead = LeadProfile.model_validate_json(row['lead_data'])
            lead.id = row['id']
            leads.append(lead)
    
    logging.info(f"Found {len(leads)} leads from {source}")
    return leads


def update_batch_schedule(batch_number: int, sent_count: int):
    """Update batch schedule with number of emails sent"""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE batch_schedule 
            SET sent_count = ?, status = CASE WHEN sent_count = total_emails THEN 'completed' ELSE 'in_progress' END,
                sent_at = CURRENT_TIMESTAMP
            WHERE batch_number = ?
        """, (sent_count, batch_number))
        conn.commit()
    logging.info(f"Updated batch {batch_number}: {sent_count} emails sent")

