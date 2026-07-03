"""
Batch Email Scheduler - Pipeline 2 Email Sender
================================================
Wrapper for batch_email_scheduler.py from root

Pipeline 2 leads are queued for daily batch sending:
- Send 50 emails per day (respects rate limits)
- Improves deliverability
- Avoids spam flags
- Automatic retry for failures

Usage:
    from pipeline2.batch_scheduler import BatchEmailScheduler
    
    scheduler = BatchEmailScheduler(batch_size=50)
    await scheduler.send_daily_batch()
"""

# Import from core
from backend.app.core.batch_email_scheduler import BatchEmailScheduler

__all__ = ['BatchEmailScheduler']


if __name__ == "__main__":
    print("Batch Email Scheduler - Pipeline 2")
    print("=" * 50)
    print("\nThis scheduler handles daily batch sending for Pipeline 2 leads")
    print("\nKey Features:")
    print("  ✅ Send 50 emails per day (configurable)")
    print("  ✅ Respects email provider rate limits")
    print("  ✅ Improves deliverability (no spam flags)")
    print("  ✅ Automatic retry for failures")
    print("  ✅ Tracks sent/failed/pending emails")
    print("\nUsage:")
    print("  from pipeline2.batch_scheduler import BatchEmailScheduler")
    print("  scheduler = BatchEmailScheduler(batch_size=50)")
    print("  await scheduler.send_daily_batch()")
