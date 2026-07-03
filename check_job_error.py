"""Check the latest pipeline job error from the database."""
import sqlite3
import json

conn = sqlite3.connect('users.db')
conn.row_factory = sqlite3.Row

rows = conn.execute(
    'SELECT id, pipeline_type, status, progress, progress_message, error, created_at, completed_at '
    'FROM pipeline_jobs ORDER BY created_at DESC LIMIT 5'
).fetchall()

if not rows:
    print("No pipeline jobs found in database.")
else:
    for r in rows:
        print("=" * 70)
        print(f"Job ID   : {r['id']}")
        print(f"Pipeline : {r['pipeline_type']}")
        print(f"Status   : {r['status']}")
        print(f"Progress : {r['progress']}%")
        print(f"Message  : {r['progress_message']}")
        print(f"Created  : {r['created_at']}")
        print(f"Completed: {r['completed_at']}")
        if r['error']:
            print(f"\n--- ERROR ---\n{r['error']}")
        print()

conn.close()
