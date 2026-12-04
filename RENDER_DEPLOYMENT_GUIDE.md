# Deploying to Render (External SaaS Setup Guide)

This application runs as a unified Full-Stack FastAPI + Static Frontend service (`SERVE_FRONTEND=true`) with multi-tenant customer isolation, per-customer Workspace Profiles, Hybrid ICP Synthesis, and live per-customer Gmail/SMTP/SendGrid email sending.

---

## Option 1: One-Click Blueprint Deploy (`render.yaml`) — Recommended

1. Push your current branch (`codex-company-aware-lead-engine` or `main`) to GitHub.
2. In the [Render Dashboard](https://dashboard.render.com/), click **New +** -> **Blueprint**.
3. Connect your GitHub repository (`aravind-vspark/lead-generation-tool`) and select the branch you pushed.
4. Render automatically reads `render.yaml`, provisions a `1 GB` persistent disk at `/var/data` (so customer signups, leads, email settings, and draft batches survive redeploys), and prompts you for your API keys:
   - `APOLLO_API_KEY` (required for Pipelines 1, 2, and 3 enrichment)
   - `SERPER_API_KEY` (required for real-time company/buying-signal web discovery)
   - `OPENAI_API_KEY` or `GROQ_API_KEY` (optional, enhances LLM email copywriting; deterministic fallback works even without it)
   - `APIFY_API_TOKEN` / `SERPAPI_API_KEY` (required for Pipeline 3 LinkedIn intent scraping)
5. Click **Apply** and wait ~60 seconds for the service to go live!

---

## Option 2: Manual Web Service (Including Render Free Tier for Testing)

If you want to test on Render's Free tier without a persistent disk:
1. Create a **New Web Service** from your GitHub repo.
2. Configure:
   - **Runtime**: `Python 3`
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `uvicorn api.main:app --host 0.0.0.0 --port $PORT`
   - **Health Check Path**: `/api/health`
3. Add Environment Variables:
   - `SERVE_FRONTEND=true`
   - `DATA_DIR=.` (Note: on Free tier without a disk, SQLite resets on redeploy/spin-down)
   - `INCLUDE_LEGACY_GLOBAL_LEADS=false`
   - `JWT_SECRET_KEY=<random-32+-char-string>`
   - `APOLLO_API_KEY`, `SERPER_API_KEY`, `OPENAI_API_KEY`, `GROQ_API_KEY`

---

## External Customer Workflow After Deployment

1. **Self-Service Sign-Up**: Customers register and immediately enter a **Starter Free Trial** workspace (no mock credit card block), with an option to upgrade to Alpha/Beta tiers in **Settings**.
2. **Workspace & Offering Profile (Settings)**: Customers enter *their own* Company Name, Website URL, Engagement Model (Custom Engineering, Staff Augmentation, Packaged SaaS, or Consulting), Value Proposition, and Booking Link (Calendly / Cal.com).
3. **Connect Sending Email (Settings)**: Customers connect their own Gmail App Password, Custom SMTP, or SendGrid API key and verify it with the **Send Test Email** button and **Check DNS Health** tool (SPF/DKIM/DMARC/MX).
4. **Hybrid ICP Synthesis & Lead Generation**: Customers describe what they build/sell (even if pre-product) and run Pipeline 1, 2, or 3.
5. **Isolated Multi-Tenant Data**: Every customer only sees their own generated leads, campaigns, email drafts, and active cadences.
