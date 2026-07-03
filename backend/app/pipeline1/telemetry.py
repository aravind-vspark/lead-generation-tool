"""
Pipeline 1 Telemetry & Metrics Tracking
========================================
Comprehensive monitoring for performance, API usage, and execution metrics

Tracks:
- Pipeline execution time (discovery, validation, enrichment)
- API calls (count, latency, success/failure)
- LLM calls (tokens, cost, latency)
- Search performance (queries executed, results found)
- Validation metrics (companies validated, rejection reasons)
- Email sending metrics (queued, sent, failed)

Usage:
    from telemetry import PipelineTelemetry
    
    telemetry = PipelineTelemetry()
    telemetry.start_phase("discovery")
    # ... do work ...
    telemetry.end_phase("discovery")
    
    # Track API call
    telemetry.track_api_call("serper", response_time=0.5, success=True)
    
    # Get report
    report = telemetry.get_report()
"""

import time
import json
import logging
from typing import Dict, List, Optional
from datetime import datetime
from dataclasses import dataclass, field, asdict
from collections import defaultdict

logger = logging.getLogger(__name__)


@dataclass
class APIMetrics:
    """Metrics for a single API"""
    total_calls: int = 0
    successful_calls: int = 0
    failed_calls: int = 0
    total_latency: float = 0.0
    min_latency: float = float('inf')
    max_latency: float = 0.0
    
    @property
    def avg_latency(self) -> float:
        return self.total_latency / self.total_calls if self.total_calls > 0 else 0.0
    
    @property
    def success_rate(self) -> float:
        return (self.successful_calls / self.total_calls * 100) if self.total_calls > 0 else 0.0


@dataclass
class LLMMetrics:
    """Metrics for LLM usage"""
    total_calls: int = 0
    total_tokens: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_cost: float = 0.0
    total_latency: float = 0.0
    
    @property
    def avg_latency(self) -> float:
        return self.total_latency / self.total_calls if self.total_calls > 0 else 0.0


@dataclass
class PhaseMetrics:
    """Metrics for a pipeline phase"""
    start_time: Optional[float] = None
    end_time: Optional[float] = None
    duration: float = 0.0
    status: str = "pending"  # pending, running, completed, failed
    
    @property
    def duration_seconds(self) -> float:
        if self.end_time and self.start_time:
            return self.end_time - self.start_time
        return 0.0


class PipelineTelemetry:
    """
    Comprehensive telemetry tracking for Pipeline 1
    """
    
    def __init__(self, pipeline_name: str = "pipeline1_verified"):
        self.pipeline_name = pipeline_name
        self.run_id = f"{pipeline_name}_{int(time.time())}"
        self.start_time = time.time()
        self.end_time: Optional[float] = None
        
        # Phase tracking
        self.phases: Dict[str, PhaseMetrics] = {
            "discovery": PhaseMetrics(),
            "validation": PhaseMetrics(),
            "lead_enrichment": PhaseMetrics(),
            "email_queueing": PhaseMetrics()
        }
        
        # API metrics by service
        self.api_metrics: Dict[str, APIMetrics] = defaultdict(APIMetrics)
        
        # LLM metrics
        self.llm_metrics = LLMMetrics()
        
        # Search metrics
        self.search_metrics = {
            "queries_executed": 0,
            "companies_found": 0,
            "discovery_method": None,
            "discovery_time": 0.0
        }
        
        # Validation metrics
        self.validation_metrics = {
            "companies_validated": 0,
            "companies_rejected": 0,
            "rejection_reasons": defaultdict(int),
            "validation_time": 0.0
        }
        
        # Lead metrics
        self.lead_metrics = {
            "decision_makers_found": 0,
            "emails_enriched": 0,
            "leads_by_tier": defaultdict(int),
            "enrichment_time": 0.0
        }
        
        # Email metrics
        self.email_metrics = {
            "emails_queued": 0,
            "emails_sent": 0,
            "emails_failed": 0,
            "send_time": 0.0
        }
        
        logger.info(f"📊 Telemetry initialized for run: {self.run_id}")
    
    # =========================================================================
    # PHASE TRACKING
    # =========================================================================
    
    def start_phase(self, phase_name: str):
        """Start tracking a pipeline phase"""
        if phase_name in self.phases:
            self.phases[phase_name].start_time = time.time()
            self.phases[phase_name].status = "running"
            logger.info(f"⏱️  Phase started: {phase_name}")
    
    def end_phase(self, phase_name: str, status: str = "completed"):
        """End tracking a pipeline phase"""
        if phase_name in self.phases:
            phase = self.phases[phase_name]
            phase.end_time = time.time()
            phase.duration = phase.end_time - phase.start_time if phase.start_time else 0.0
            phase.status = status
            logger.info(f"✅ Phase {status}: {phase_name} ({phase.duration:.2f}s)")
    
    # =========================================================================
    # API TRACKING
    # =========================================================================
    
    def track_api_call(
        self,
        api_name: str,
        response_time: float,
        success: bool = True,
        error: Optional[str] = None
    ):
        """Track an API call"""
        metrics = self.api_metrics[api_name]
        metrics.total_calls += 1
        metrics.total_latency += response_time
        metrics.min_latency = min(metrics.min_latency, response_time)
        metrics.max_latency = max(metrics.max_latency, response_time)
        
        if success:
            metrics.successful_calls += 1
        else:
            metrics.failed_calls += 1
            if error:
                logger.warning(f"API call failed: {api_name} - {error}")
    
    # =========================================================================
    # LLM TRACKING
    # =========================================================================
    
    def track_llm_call(
        self,
        tokens: int = 0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        cost: float = 0.0,
        latency: float = 0.0
    ):
        """Track an LLM call"""
        self.llm_metrics.total_calls += 1
        self.llm_metrics.total_tokens += tokens
        self.llm_metrics.prompt_tokens += prompt_tokens
        self.llm_metrics.completion_tokens += completion_tokens
        self.llm_metrics.total_cost += cost
        self.llm_metrics.total_latency += latency
    
    # =========================================================================
    # SEARCH TRACKING
    # =========================================================================
    
    def track_search(
        self,
        queries_executed: int,
        companies_found: int,
        discovery_method: str,
        search_time: float
    ):
        """Track search/discovery metrics"""
        self.search_metrics["queries_executed"] = queries_executed
        self.search_metrics["companies_found"] = companies_found
        self.search_metrics["discovery_method"] = discovery_method
        self.search_metrics["discovery_time"] = search_time
    
    # =========================================================================
    # VALIDATION TRACKING
    # =========================================================================
    
    def track_validation(
        self,
        validated: int,
        rejected: int,
        rejection_reason: Optional[str] = None,
        validation_time: float = 0.0
    ):
        """Track validation metrics"""
        self.validation_metrics["companies_validated"] += validated
        self.validation_metrics["companies_rejected"] += rejected
        self.validation_metrics["validation_time"] = validation_time
        
        if rejection_reason:
            self.validation_metrics["rejection_reasons"][rejection_reason] += 1
    
    # =========================================================================
    # LEAD TRACKING
    # =========================================================================
    
    def track_lead_enrichment(
        self,
        decision_makers_found: int,
        emails_enriched: int,
        tier: Optional[str] = None,
        enrichment_time: float = 0.0
    ):
        """Track lead enrichment metrics"""
        self.lead_metrics["decision_makers_found"] += decision_makers_found
        self.lead_metrics["emails_enriched"] += emails_enriched
        self.lead_metrics["enrichment_time"] = enrichment_time
        
        if tier:
            self.lead_metrics["leads_by_tier"][tier] += 1
    
    # =========================================================================
    # EMAIL TRACKING
    # =========================================================================
    
    def track_email(
        self,
        queued: int = 0,
        sent: int = 0,
        failed: int = 0,
        send_time: float = 0.0
    ):
        """Track email metrics"""
        self.email_metrics["emails_queued"] += queued
        self.email_metrics["emails_sent"] += sent
        self.email_metrics["emails_failed"] += failed
        self.email_metrics["send_time"] = send_time
    
    # =========================================================================
    # REPORTING
    # =========================================================================
    
    def finalize(self):
        """Finalize the telemetry run"""
        self.end_time = time.time()
        logger.info(f"📊 Telemetry finalized: {self.run_id}")
    
    def get_total_runtime(self) -> float:
        """Get total pipeline runtime"""
        if self.end_time:
            return self.end_time - self.start_time
        return time.time() - self.start_time
    
    def get_report(self) -> Dict:
        """Generate comprehensive telemetry report"""
        total_runtime = self.get_total_runtime()
        
        # Convert API metrics to dict
        api_report = {}
        for api_name, metrics in self.api_metrics.items():
            api_report[api_name] = {
                "total_calls": metrics.total_calls,
                "successful": metrics.successful_calls,
                "failed": metrics.failed_calls,
                "success_rate": f"{metrics.success_rate:.1f}%",
                "avg_latency": f"{metrics.avg_latency:.2f}s",
                "min_latency": f"{metrics.min_latency:.2f}s",
                "max_latency": f"{metrics.max_latency:.2f}s"
            }
        
        # Phase breakdown
        phase_report = {}
        for phase_name, phase in self.phases.items():
            if phase.status != "pending":
                phase_report[phase_name] = {
                    "status": phase.status,
                    "duration": f"{phase.duration:.2f}s",
                    "percentage": f"{(phase.duration / total_runtime * 100):.1f}%" if total_runtime > 0 else "0%"
                }
        
        report = {
            "run_id": self.run_id,
            "pipeline": self.pipeline_name,
            "timestamp": datetime.now().isoformat(),
            "total_runtime": f"{total_runtime:.2f}s",
            
            "phases": phase_report,
            
            "api_calls": api_report,
            
            "llm_usage": {
                "total_calls": self.llm_metrics.total_calls,
                "total_tokens": self.llm_metrics.total_tokens,
                "prompt_tokens": self.llm_metrics.prompt_tokens,
                "completion_tokens": self.llm_metrics.completion_tokens,
                "total_cost": f"${self.llm_metrics.total_cost:.4f}",
                "avg_latency": f"{self.llm_metrics.avg_latency:.2f}s"
            },
            
            "search": self.search_metrics,
            
            "validation": {
                **self.validation_metrics,
                "rejection_reasons": dict(self.validation_metrics["rejection_reasons"]),
                "validation_rate": f"{(self.validation_metrics['companies_validated'] / (self.validation_metrics['companies_validated'] + self.validation_metrics['companies_rejected']) * 100):.1f}%" 
                    if (self.validation_metrics['companies_validated'] + self.validation_metrics['companies_rejected']) > 0 else "0%"
            },
            
            "leads": {
                **self.lead_metrics,
                "leads_by_tier": dict(self.lead_metrics["leads_by_tier"]),
                "email_enrichment_rate": f"{(self.lead_metrics['emails_enriched'] / self.lead_metrics['decision_makers_found'] * 100):.1f}%"
                    if self.lead_metrics['decision_makers_found'] > 0 else "0%"
            },
            
            "emails": self.email_metrics
        }
        
        return report
    
    def print_report(self):
        """Print formatted telemetry report"""
        report = self.get_report()
        
        print("\n" + "="*90)
        print(f"📊 PIPELINE TELEMETRY REPORT - {report['run_id']}")
        print("="*90)
        
        print(f"\n⏱️  Total Runtime: {report['total_runtime']}")
        
        print("\n📈 Phase Breakdown:")
        for phase_name, phase_data in report['phases'].items():
            print(f"   {phase_name}: {phase_data['duration']} ({phase_data['percentage']})")
        
        if report['api_calls']:
            print("\n🌐 API Calls:")
            for api_name, api_data in report['api_calls'].items():
                print(f"   {api_name}:")
                print(f"      Total: {api_data['total_calls']} | Success Rate: {api_data['success_rate']}")
                print(f"      Latency: avg={api_data['avg_latency']}, min={api_data['min_latency']}, max={api_data['max_latency']}")
        
        if report['llm_usage']['total_calls'] > 0:
            print("\n🤖 LLM Usage:")
            llm = report['llm_usage']
            print(f"   Calls: {llm['total_calls']} | Tokens: {llm['total_tokens']}")
            print(f"   Cost: {llm['total_cost']} | Avg Latency: {llm['avg_latency']}")
        
        print("\n🔍 Search:")
        search = report['search']
        print(f"   Method: {search['discovery_method']}")
        print(f"   Queries: {search['queries_executed']} | Companies Found: {search['companies_found']}")
        print(f"   Search Time: {search['discovery_time']:.2f}s")
        
        print("\n✅ Validation:")
        val = report['validation']
        print(f"   Validated: {val['companies_validated']} | Rejected: {val['companies_rejected']}")
        print(f"   Validation Rate: {val['validation_rate']}")
        print(f"   Validation Time: {val['validation_time']:.2f}s")
        
        print("\n👥 Leads:")
        leads = report['leads']
        print(f"   Decision Makers: {leads['decision_makers_found']}")
        print(f"   Emails Enriched: {leads['emails_enriched']} ({leads['email_enrichment_rate']})")
        print(f"   Enrichment Time: {leads['enrichment_time']:.2f}s")
        if leads['leads_by_tier']:
            print(f"   By Tier: {leads['leads_by_tier']}")
        
        print("\n📧 Emails:")
        emails = report['emails']
        print(f"   Queued: {emails['emails_queued']} | Sent: {emails['emails_sent']} | Failed: {emails['emails_failed']}")
        
        print("\n" + "="*90)
    
    def save_report(self, filename: Optional[str] = None):
        """Save telemetry report to JSON file"""
        if not filename:
            filename = f"telemetry_{self.run_id}.json"
        
        report = self.get_report()
        
        try:
            with open(filename, 'w') as f:
                json.dump(report, f, indent=2)
        except OSError as exc:
            logger.warning(f"Could not save telemetry report {filename}: {exc}")
            return None
        
        logger.info(f"📊 Telemetry report saved: {filename}")
        return filename
