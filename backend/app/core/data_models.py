# data_models.py

from pydantic import BaseModel, EmailStr, Field
from typing import Optional, List


class DecisionMaker(BaseModel):
    """Data model for a single decision maker."""
    name: Optional[str] = None
    title: Optional[str] = None
    linkedin_url: Optional[str] = None
    email: Optional[EmailStr] = None
    data_source: Optional[str] = None


class EnrichmentData(BaseModel):
    """Data model for enriched company and prospect information."""
    summary: Optional[str] = None
    funding: Optional[str] = None
    news: Optional[dict] = None  # {"headline": "...", "link": "..."}
    company_size: Optional[str] = None
    location: Optional[str] = None
    business_model: Optional[str] = None
    tech_stack: Optional[List[str]] = None
    classifications: Optional[List[dict]] = None
    signals: Optional[List[dict]] = None
    sources: Optional[List[dict]] = None
    firmographics: Optional[dict] = None
    pain_points: Optional[List[str]] = None


class EmailContent(BaseModel):
    """Data model for the generated email."""
    subject: str
    body: str
    score: Optional[int] = None
    feedback: Optional[str] = None


class LeadProfile(BaseModel):
    """The central data model for a single lead throughout its lifecycle."""
    id: Optional[int] = None
    company_name: str
    company_id: Optional[str] = None
    website: Optional[str] = None
    linkedin_url: Optional[str] = None
    industry: Optional[str] = None
    company_profile: Optional[dict] = None
    company_intelligence: Optional[dict] = None

    # Information about the target person
    decision_maker: DecisionMaker = Field(default_factory=DecisionMaker)

    # Data gathered during the process
    enrichment_data: Optional[EnrichmentData] = None
    priority_score: Optional[int] = None
    revenue_intelligence: Optional[dict] = None

    # The final output
    personalized_email: Optional[EmailContent] = None

    # Status tracking for the state machine
    status: str = "new"

    # Pipeline tracking
    pipeline_source: Optional[str] = None

    # Email conversation thread
    email_thread: Optional[List[dict]] = None

    # To log any errors
    error_log: Optional[str] = None
    campaign_result: Optional[str] = None

    def to_json(self):
        return self.model_dump_json(indent=2)

    @classmethod
    def from_json(cls, json_str: str):
        return cls.model_validate_json(json_str)
