# Running Pipelines Directly

All pipelines can now be run directly from their folders without test files.

## Pipeline 1 - Verified Lead Generation (Agent-Based)

**Purpose:** Multi-tier discovery with validation (Parallel AI → Serper → SerpAPI)

```powershell
# Run from pipeline1 folder
cd backend/app/pipeline1
python runner.py

# Or from project root
python backend/app/pipeline1/runner.py
```

**Required API Keys (.env):**
- `APOLLO_API_KEY` - Contact search and email enrichment
- `SERPER_API_KEY` - Intent/company validation and fallback discovery
- `SERPAPI_API_KEY` or `SERPAPI_KEY` - Structured search fallback
- `PARALLEL_API_KEY` - Optional primary company discovery

**Output:** `pipeline1_verified_results.json`

---

## Pipeline 2 - Volume Lead Generation (Apollo Direct)

**Purpose:** Bulk ICP search for 100-500 leads instantly

```powershell
# Run from pipeline2 folder
cd backend/app/pipeline2
python pipeline2_runner.py

# Or from project root
python backend/app/pipeline2/pipeline2_runner.py
```

**Required API Keys (.env):**
- `APOLLO_API_KEY` - ICP search and email enrichment
- `SERPER_API_KEY` - Optional company intent verification when `verify_intent` is enabled

**Output:** `pipeline2_results.json`

---

## Pipeline 3 - Intent-Based Lead Generation (LinkedIn Posts)

**Purpose:** Find high-intent leads from LinkedIn post engagement

```powershell
# Run from pipeline3 folder
cd backend/app/pipeline3
python pipeline_runner.py

# Or from project root
python backend/app/pipeline3/pipeline_runner.py
```

**Required API Keys (.env):**
- `APIFY_API_TOKEN` or `APIFY_API_KEY` - LinkedIn post/comment collection
- `SERPAPI_API_KEY` or `SERPAPI_KEY` - Public LinkedIn search fallback and company-domain resolution
- `APOLLO_API_KEY` - Profile enrichment and alternate decision-maker search
- `GROQ_API_KEY` - Optional social-intent analyst

**Output:** `pipeline3_results.json`

---

## Configuration

Edit the ICP configuration in each pipeline's `main()` function:

**Pipeline 1 example:**
```python
icp_config = {
    "topic": "AI automation for lead generation",
    "domains": "Manufacturing, Real Estate",
    "titles": "CEO, Founder, VP Sales",
    "locations": "United States",
    "num_companies": 5
}
```

**Pipeline 2 example:**
```python
icp_inputs = {
    "topic": "AI adoption",
    "domains": "Manufacturing, Real Estate",
    "titles": "CEO, Founder, VP Sales",
    "locations": "United States",
    "num_leads": 100
}
```

**Pipeline 3 example:**
```python
icp_params = {
    "topic": "AI-powered analytics",
    "domains": "Healthcare, E-commerce",
    "titles": "CTO, VP Engineering, Head of Data",
    "locations": "United States",
    "num_leads": 10
}
```

---

## Troubleshooting

**Import Errors:**
- All pipelines now use absolute imports (`from backend.app...`)
- Path setup is automatic - no need to modify PYTHONPATH

**API Key Issues:**
- Ensure `.env` file is in project root
- Check key names match exactly (e.g., `APOLLO_API_KEY` not `Apollo_API_Key`)
- Verify keys are not wrapped in quotes in .env file

**No Results:**
- Check API key tiers (free tiers have limits)
- Try broader ICP criteria (location, titles, industries)
- Review debug output for API response details
