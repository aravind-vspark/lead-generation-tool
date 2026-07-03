"""
Email Batch Scheduler
Handles daily batch sending of emails (50/day) from Pipeline 2
Respects email provider rate limits and improves deliverability
"""

import asyncio
import logging
from datetime import datetime, timedelta
from typing import List, Dict
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

from backend.app.core import database
from backend.app.core import config
from backend.app.core.config import settings
from backend.app.core.email_providers import EmailSenderTool

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Initialize email sender
email_tool = EmailSenderTool()



class BatchEmailScheduler:
    """Manages daily batch email sending"""
    
    def __init__(self, batch_size: int = 50, delay_between_emails: float = 0.5):
        """
        Initialize scheduler
        
        Args:
            batch_size: Max emails per day (default 50)
            delay_between_emails: Seconds to wait between emails (default 0.5)
        """
        self.batch_size = batch_size
        self.delay_between_emails = delay_between_emails
        self.use_sendgrid = getattr(settings, 'email_provider', 'gmail').lower() == 'sendgrid'
    
    async def send_daily_batch(self, scheduled_date: str = None) -> Dict:
        """
        Send queued emails for a specific date
        
        Args:
            scheduled_date: Date to send (YYYY-MM-DD format). Default: today
        
        Returns:
            {
                "status": "success",
                "date": str,
                "sent": int,
                "failed": int,
                "details": [...]
            }
        """
        if not scheduled_date:
            scheduled_date = datetime.now().strftime("%Y-%m-%d")
        
        logger.info(f"📅 Starting batch send for {scheduled_date}")
        
        # Get all queued emails for this date
        queued_emails = database.get_queued_emails_for_date(scheduled_date)
        
        if not queued_emails:
            logger.info(f"ℹ️ No queued emails for {scheduled_date}")
            return {
                "status": "success",
                "date": scheduled_date,
                "sent": 0,
                "failed": 0,
                "message": "No queued emails for this date"
            }
        
        logger.info(f"📧 Found {len(queued_emails)} queued emails")
        
        # Send up to batch_size emails
        emails_to_send = queued_emails[:self.batch_size]
        
        sent_count = 0
        failed_count = 0
        details = []
        
        for email_obj in emails_to_send:
            try:
                # Send email
                success = await self._send_single_email(email_obj)
                
                if success:
                    # Mark as sent in database
                    database.mark_email_as_sent(email_obj['id'])
                    sent_count += 1
                    details.append({
                        "email": email_obj['recipient_email'],
                        "status": "sent",
                        "timestamp": datetime.now().isoformat()
                    })
                    logger.info(f"✅ Sent to {email_obj['recipient_email']}")
                else:
                    failed_count += 1
                    details.append({
                        "email": email_obj['recipient_email'],
                        "status": "failed",
                        "reason": "Email send failed"
                    })
                    logger.warning(f"❌ Failed to send to {email_obj['recipient_email']}")
                
                # Delay between emails to avoid rate limiting
                if email_obj != emails_to_send[-1]:  # Don't delay after last email
                    await asyncio.sleep(self.delay_between_emails)
            
            except Exception as e:
                failed_count += 1
                logger.error(f"❌ Error sending to {email_obj['recipient_email']}: {e}")
                details.append({
                    "email": email_obj['recipient_email'],
                    "status": "failed",
                    "reason": str(e)
                })
        
        # Update batch schedule
        batch_number = emails_to_send[0].get('batch_number')
        database.update_batch_schedule(batch_number, sent_count)
        
        result = {
            "status": "success",
            "date": scheduled_date,
            "sent": sent_count,
            "failed": failed_count,
            "batch_number": batch_number,
            "remaining_in_queue": len(queued_emails) - self.batch_size,
            "details": details
        }
        
        logger.info(f"✅ Batch complete: {sent_count} sent, {failed_count} failed")
        return result
    
    async def _send_single_email(self, email_obj: Dict) -> bool:
        """Send a single email"""
        try:
            recipient = email_obj['recipient_email']
            subject = email_obj['email_subject']
            body = email_obj['email_body']
            
            # Use EmailSenderTool to send via Gmail
            success = email_tool.send_email(
                to_email=recipient,
                subject=subject,
                body=body
            )
            return success
        
        except Exception as e:
            logger.error(f"Error sending email: {e}")
            return False
    
    async def schedule_daily_sends(self, start_date: str = None, num_days: int = 7):
        """
        Schedule automatic sends for multiple days
        
        Args:
            start_date: Starting date (YYYY-MM-DD). Default: today
            num_days: Number of days to schedule (default 7)
        """
        if not start_date:
            start_date = datetime.now().strftime("%Y-%m-%d")
        
        start_dt = datetime.strptime(start_date, "%Y-%m-%d")
        
        logger.info(f"📅 Scheduling sends for {num_days} days starting {start_date}")
        
        schedule_results = []
        
        for day_offset in range(num_days):
            send_date = (start_dt + timedelta(days=day_offset)).strftime("%Y-%m-%d")
            
            # Check if there are emails queued for this date
            queued_count = len(database.get_queued_emails_for_date(send_date))
            
            if queued_count > 0:
                logger.info(f"📅 {send_date}: {queued_count} emails queued")
                schedule_results.append({
                    "date": send_date,
                    "queued": queued_count,
                    "batches": (queued_count + self.batch_size - 1) // self.batch_size
                })
        
        return {
            "status": "success",
            "schedule": schedule_results,
            "total_days": len(schedule_results),
            "total_queued": sum(r['queued'] for r in schedule_results)
        }


class CronJobScheduler:
    """Simple cron-like scheduler for daily email batches"""
    
    def __init__(self, scheduler: BatchEmailScheduler):
        """Initialize with BatchEmailScheduler"""
        self.scheduler = scheduler
        self.running = False
    
    async def start_daily_scheduler(self, send_time_hour: int = 9):
        """
        Start automatic daily scheduler
        
        Args:
            send_time_hour: Hour of day to send (0-23, default 9 AM)
        """
        self.running = True
        logger.info(f"⏰ Daily scheduler started. Sending emails daily at {send_time_hour}:00")
        
        while self.running:
            now = datetime.now()
            send_datetime = now.replace(hour=send_time_hour, minute=0, second=0, microsecond=0)
            
            # If past send time today, schedule for tomorrow
            if now > send_datetime:
                send_datetime += timedelta(days=1)
            
            # Calculate sleep duration
            wait_seconds = (send_datetime - now).total_seconds()
            
            logger.info(f"⏰ Next send scheduled for {send_datetime}")
            
            # Sleep until send time
            await asyncio.sleep(wait_seconds)
            
            if self.running:
                # Send today's batch
                await self.scheduler.send_daily_batch()
    
    def stop(self):
        """Stop the scheduler"""
        self.running = False
        logger.info("⏰ Scheduler stopped")


# Global instances
scheduler = BatchEmailScheduler()
cron_scheduler = CronJobScheduler(scheduler)
