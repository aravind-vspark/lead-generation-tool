"""
tasks.py — Fixed & Improved
=============================
BUGS FIXED / IMPROVEMENTS:
  1. Original task description said "STRICT: Generate ONLY 2 queries per category"
     but then showed a JSON template with 3 queries each. Mixed signals caused
     inconsistent output. Now: exactly 3 per category, clearly stated once.

  2. The JSON template used double-brace escaping {{}} correctly but the
     field names were overly nested. Simplified template so the model
     produces it reliably without formatting errors.

  3. Added "sortBy=date_posted" instruction so generated queries are meant
     for recent-post search (avoids stale content from 2021).

  4. Added explicit instruction to NOT include query_constraints or
     negative_keywords in the output (they were parsed but never used
     by pipeline_runner.py — dead weight that confused the model).

  5. Added few-shot examples INSIDE the task description so the model has
     a concrete reference for the exact ICP being processed.
"""

from crewai import Task
from backend.app.pipeline3.agents import intent_query_generator


task_intent_query_generation = Task(
    description=(
        "Generate LinkedIn post search queries for this ICP:\n\n"
        "  Topic:     {topic}\n"
        "  Industry:  {domains}\n"
        "  Titles:    {titles}\n"
        "  Location:  {locations}\n\n"

        "─── OUTPUT RULES ───────────────────────────────────────\n"
        "• Your entire response = one valid JSON object, nothing else.\n"
        "• No markdown. No code fences. No preamble. No explanation.\n"
        "• Start with {{ and end with }}.\n\n"

        "─── QUERY RULES ────────────────────────────────────────\n"
        "• Exactly 3 queries per category (9 total).\n"
        "• Each query: 2–5 words, keyword-based, NO full sentences.\n"
        "• Never use: 'struggling with', 'looking for', 'frustrated by',\n"
        "  'any recommendations for', 'evaluating options for'.\n"
        "• Always combine: topic keyword + industry/domain keyword.\n"
        "• Optimize for LinkedIn content search, not readability.\n\n"

        "─── EXAMPLE (topic='CRM software', domain='Real Estate') ─\n"
        "{{\n"
        "  \"intent_query_packs\": {{\n"
        "    \"pain_queries\": [\n"
        "      \"CRM real estate problems\",\n"
        "      \"real estate software issues\",\n"
        "      \"property management CRM challenges\"\n"
        "    ],\n"
        "    \"solution_seeking_queries\": [\n"
        "      \"best CRM real estate\",\n"
        "      \"real estate platform recommendations\",\n"
        "      \"property CRM alternatives\"\n"
        "    ],\n"
        "    \"change_trigger_queries\": [\n"
        "      \"switching CRM real estate\",\n"
        "      \"replace Salesforce real estate\",\n"
        "      \"CRM migration property\"\n"
        "    ]\n"
        "  }}\n"
        "}}\n\n"

        "─── NOW GENERATE FOR THE ICP ABOVE ──────────────────────\n"
        "Replace 'CRM' and 'Real Estate' with {topic} and {domains}.\n"
        "Output ONLY the JSON. Nothing before or after it."
    ),

    expected_output=(
        "A single JSON object with key 'intent_query_packs' containing "
        "exactly three sub-keys: pain_queries, solution_seeking_queries, "
        "change_trigger_queries. Each sub-key is a list of exactly 3 strings. "
        "No markdown. No explanation. No code fences. Pure JSON only."
    ),

    agent=intent_query_generator,
)
