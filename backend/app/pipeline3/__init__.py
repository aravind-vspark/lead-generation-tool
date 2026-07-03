"""
Pipeline 3 - Intent-Based Lead Discovery
High-signal, low-volume lead generation using AI-powered intent analysis

This pipeline finds buyers expressing intent on LinkedIn through:
1. Agent-generated search queries targeting pain/solution/change language
2. Apify LinkedIn post/comment collection with SerpAPI fallback
3. Multi-stage intent scoring (light filter → full analysis)
4. Gated Apollo enrichment (only qualified leads)

Modules:
- pipeline_runner: Main orchestrator with 7-step workflow
- agents: CrewAI agent for intent query generation
- tasks: Task definitions for agent execution
- intent_scoring_engine: 0-100 scoring system with vendor filtering
- collectors: LinkedIn collector providers for Apify, SerpAPI, and Bright Data
- apollo_enrichment: Gated email enrichment with Apollo API
- response_builder: Structured responses for no-intent scenarios

Usage:
    python pipeline3/pipeline_runner.py
"""

__version__ = "1.0.0"
__author__ = "Vspark Lead Generation Tool"

__all__ = [
    "run_pipeline",
    "IntentScoringEngine",
    "ApolloEnricher",
    "build_no_intent_response",
    "build_low_quality_response",
    "build_success_response"
]


def __getattr__(name):
    if name == "run_pipeline":
        from .pipeline_runner import run_pipeline
        return run_pipeline
    if name == "IntentScoringEngine":
        from .intent_scoring_engine import IntentScoringEngine
        return IntentScoringEngine
    if name == "ApolloEnricher":
        from .apollo_enrichment import ApolloEnricher
        return ApolloEnricher
    if name in {"build_no_intent_response", "build_low_quality_response", "build_success_response"}:
        from . import response_builder
        return getattr(response_builder, name)
    raise AttributeError(name)
