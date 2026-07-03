"""
Real-Time Progress Tracking with WebSocket
Provides live updates to frontend during lead generation
"""

import json
import logging
import asyncio
from typing import Dict, List, Optional, Set
from datetime import datetime
from enum import Enum
from dataclasses import dataclass, asdict
from fastapi import WebSocket, WebSocketDisconnect

class ProgressStage(Enum):
    """Pipeline stages for progress tracking"""
    INITIALIZING = "initializing"
    WEB_SEARCH = "web_search"
    LINKEDIN_COMPANY_LOOKUP = "linkedin_company_lookup"
    DECISION_MAKER_SEARCH = "decision_maker_search"
    PROFILE_ENRICHMENT = "profile_enrichment"
    EMAIL_VERIFICATION = "email_verification"
    COMPANY_ENRICHMENT = "company_enrichment"
    LEAD_SCORING = "lead_scoring"
    EMAIL_GENERATION = "email_generation"
    QA_REVIEW = "qa_review"
    COMPLETED = "completed"
    ERROR = "error"

@dataclass
class ProgressUpdate:
    """Progress update message"""
    stage: str
    message: str
    progress_percent: float
    current_item: int
    total_items: int
    timestamp: str
    details: Dict = None
    cost_so_far: float = 0.0
    
    def to_json(self) -> str:
        return json.dumps(asdict(self))

class ProgressTracker:
    """
    Tracks progress of lead generation pipeline and broadcasts to connected clients
    """
    
    def __init__(self):
        self.logger = logging.getLogger(__name__)
        self.active_connections: Set[WebSocket] = set()
        self.session_data: Dict[str, Dict] = {}  # session_id -> progress data
    
    async def connect(self, websocket: WebSocket, session_id: str):
        """Register new WebSocket connection"""
        await websocket.accept()
        self.active_connections.add(websocket)
        self.session_data[session_id] = {
            'connected_at': datetime.now().isoformat(),
            'current_stage': ProgressStage.INITIALIZING.value,
            'progress_percent': 0,
            'websocket': websocket
        }
        self.logger.info(f"📡 WebSocket connected: {session_id}")
        
        # Send initial connection message
        await self.send_update(
            session_id=session_id,
            stage=ProgressStage.INITIALIZING,
            message="Connected to progress tracker",
            progress_percent=0,
            current_item=0,
            total_items=0
        )
    
    def disconnect(self, websocket: WebSocket, session_id: str):
        """Remove WebSocket connection"""
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
        if session_id in self.session_data:
            del self.session_data[session_id]
        self.logger.info(f"📡 WebSocket disconnected: {session_id}")
    
    async def send_update(
        self,
        session_id: str,
        stage: ProgressStage,
        message: str,
        progress_percent: float,
        current_item: int,
        total_items: int,
        details: Dict = None,
        cost_so_far: float = 0.0
    ):
        """
        Send progress update to connected client
        
        Args:
            session_id: Unique session identifier
            stage: Current pipeline stage
            message: Human-readable status message
            progress_percent: Overall progress (0-100)
            current_item: Current item being processed
            total_items: Total items to process
            details: Additional details (agent output, errors, etc.)
            cost_so_far: Running cost total
        """
        if session_id not in self.session_data:
            self.logger.warning(f"Session {session_id} not found, skipping update")
            return
        
        update = ProgressUpdate(
            stage=stage.value,
            message=message,
            progress_percent=min(progress_percent, 100),
            current_item=current_item,
            total_items=total_items,
            timestamp=datetime.now().isoformat(),
            details=details or {},
            cost_so_far=cost_so_far
        )
        
        # Update session data
        self.session_data[session_id].update({
            'current_stage': stage.value,
            'progress_percent': progress_percent,
            'last_message': message,
            'updated_at': update.timestamp
        })
        
        # Send to WebSocket
        websocket = self.session_data[session_id].get('websocket')
        if websocket and websocket in self.active_connections:
            try:
                await websocket.send_text(update.to_json())
                self.logger.debug(f"📤 Progress update sent: {message} ({progress_percent:.1f}%)")
            except Exception as e:
                self.logger.error(f"Failed to send WebSocket update: {e}")
                self.disconnect(websocket, session_id)
    
    async def send_error(self, session_id: str, error_message: str, details: Dict = None):
        """Send error notification"""
        await self.send_update(
            session_id=session_id,
            stage=ProgressStage.ERROR,
            message=f"Error: {error_message}",
            progress_percent=0,
            current_item=0,
            total_items=0,
            details=details or {'error': error_message}
        )
    
    async def send_completion(self, session_id: str, leads_generated: int, total_cost: float):
        """Send completion notification"""
        await self.send_update(
            session_id=session_id,
            stage=ProgressStage.COMPLETED,
            message=f"Pipeline completed! Generated {leads_generated} leads",
            progress_percent=100,
            current_item=leads_generated,
            total_items=leads_generated,
            details={
                'leads_generated': leads_generated,
                'total_cost': total_cost,
                'completed_at': datetime.now().isoformat()
            },
            cost_so_far=total_cost
        )


# Global tracker instance
progress_tracker = ProgressTracker()


class PipelineProgressReporter:
    """
    Helper class to report progress during pipeline execution
    Use this in agents and tasks to send real-time updates
    """
    
    def __init__(self, session_id: str, total_leads: int):
        self.session_id = session_id
        self.total_leads = total_leads
        self.current_lead = 0
        self.logger = logging.getLogger(__name__)
    
    async def report_web_search(self, query: str, results_found: int):
        """Report web search progress"""
        await progress_tracker.send_update(
            session_id=self.session_id,
            stage=ProgressStage.WEB_SEARCH,
            message=f"Searching web for companies: '{query}'",
            progress_percent=10,
            current_item=0,
            total_items=self.total_leads,
            details={'query': query, 'results_found': results_found}
        )
    
    async def report_linkedin_company_lookup(self, company_name: str, current: int):
        """Report LinkedIn company lookup progress"""
        progress = 10 + (current / self.total_leads) * 15  # 10-25% range
        await progress_tracker.send_update(
            session_id=self.session_id,
            stage=ProgressStage.LINKEDIN_COMPANY_LOOKUP,
            message=f"Verifying company on LinkedIn: {company_name}",
            progress_percent=progress,
            current_item=current,
            total_items=self.total_leads,
            details={'company': company_name}
        )
    
    async def report_decision_maker_search(self, company_name: str, titles: List[str], found_count: int):
        """Report decision maker search progress"""
        progress = 25 + (self.current_lead / self.total_leads) * 20  # 25-45% range
        await progress_tracker.send_update(
            session_id=self.session_id,
            stage=ProgressStage.DECISION_MAKER_SEARCH,
            message=f"Finding decision makers at {company_name}",
            progress_percent=progress,
            current_item=self.current_lead,
            total_items=self.total_leads,
            details={'company': company_name, 'titles': titles, 'found': found_count}
        )
    
    async def report_profile_enrichment(self, person_name: str, current: int, total: int):
        """Report profile enrichment progress"""
        progress = 45 + (current / total) * 15  # 45-60% range
        await progress_tracker.send_update(
            session_id=self.session_id,
            stage=ProgressStage.PROFILE_ENRICHMENT,
            message=f"Enriching profile: {person_name}",
            progress_percent=progress,
            current_item=current,
            total_items=total,
            details={'person': person_name}
        )
    
    async def report_email_verification(self, person_name: str, email_found: bool):
        """Report email verification progress"""
        progress = 60 + (self.current_lead / self.total_leads) * 10  # 60-70% range
        status = "✅ Found" if email_found else "❌ Not found"
        await progress_tracker.send_update(
            session_id=self.session_id,
            stage=ProgressStage.EMAIL_VERIFICATION,
            message=f"Verifying email for {person_name}: {status}",
            progress_percent=progress,
            current_item=self.current_lead,
            total_items=self.total_leads,
            details={'person': person_name, 'email_found': email_found}
        )
    
    async def report_company_enrichment(self, company_name: str):
        """Report company enrichment progress"""
        progress = 70 + (self.current_lead / self.total_leads) * 10  # 70-80% range
        await progress_tracker.send_update(
            session_id=self.session_id,
            stage=ProgressStage.COMPANY_ENRICHMENT,
            message=f"Enriching company data: {company_name}",
            progress_percent=progress,
            current_item=self.current_lead,
            total_items=self.total_leads,
            details={'company': company_name}
        )
    
    async def report_lead_scoring(self, lead_name: str, score: int):
        """Report lead scoring progress"""
        progress = 80 + (self.current_lead / self.total_leads) * 5  # 80-85% range
        await progress_tracker.send_update(
            session_id=self.session_id,
            stage=ProgressStage.LEAD_SCORING,
            message=f"Scoring lead: {lead_name} (Score: {score}/100)",
            progress_percent=progress,
            current_item=self.current_lead,
            total_items=self.total_leads,
            details={'lead': lead_name, 'score': score}
        )
    
    async def report_email_generation(self, lead_name: str):
        """Report email generation progress"""
        progress = 85 + (self.current_lead / self.total_leads) * 10  # 85-95% range
        await progress_tracker.send_update(
            session_id=self.session_id,
            stage=ProgressStage.EMAIL_GENERATION,
            message=f"Generating personalized email for {lead_name}",
            progress_percent=progress,
            current_item=self.current_lead,
            total_items=self.total_leads,
            details={'lead': lead_name}
        )
    
    async def report_qa_review(self, lead_name: str, quality_score: int):
        """Report QA review progress"""
        progress = 95 + (self.current_lead / self.total_leads) * 5  # 95-100% range
        await progress_tracker.send_update(
            session_id=self.session_id,
            stage=ProgressStage.QA_REVIEW,
            message=f"QA review for {lead_name} (Quality: {quality_score}/100)",
            progress_percent=progress,
            current_item=self.current_lead,
            total_items=self.total_leads,
            details={'lead': lead_name, 'quality_score': quality_score}
        )
        
        self.current_lead += 1
    
    async def report_error(self, error_message: str, details: Dict = None):
        """Report error"""
        await progress_tracker.send_error(
            session_id=self.session_id,
            error_message=error_message,
            details=details
        )
    
    async def report_completion(self, leads_generated: int, total_cost: float):
        """Report pipeline completion"""
        await progress_tracker.send_completion(
            session_id=self.session_id,
            leads_generated=leads_generated,
            total_cost=total_cost
        )
