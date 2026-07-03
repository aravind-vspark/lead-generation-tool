# Lead Generation Tool

Autonomous B2B lead generation app with three pipelines:

- Pipeline 1: verified, quality-first leads
- Pipeline 2: Apollo volume leads
- Pipeline 3: LinkedIn post/comment intent discovery with Apollo enrichment

## Local Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

Fill `.env` with your provider keys.

## Run Backend

```powershell
python -B -m uvicorn api.main:app --host 127.0.0.1 --port 8002 --no-access-log --log-level warning
```

## Run Frontend

Open a second terminal:

```powershell
cd frontend
python -B -m http.server 8080 --bind 127.0.0.1
```

Then open:

```text
http://127.0.0.1:8080/?apiBase=http%3A%2F%2F127.0.0.1%3A8002%2Fapi
```

## Notes

Do not commit `.env`, local databases, logs, Apollo/LinkedIn caches, or generated lead exports. They are ignored by `.gitignore`.
