"""Pydantic schemas for the Unified Lead Graph."""

from typing import Any, Dict, List, Optional

try:
    from pydantic.v1 import BaseModel, Field
except ImportError:
    from pydantic import BaseModel, Field


class PersonNode(BaseModel):
    name: str = ""
    title: str = ""
    linkedin_url: str = ""
    email: Optional[str] = None
    phone: Optional[str] = None
    location: str = ""


class AccountNode(BaseModel):
    name: str = ""
    domain: str = ""
    industry: str = ""
    company_size: Any = None
    location: str = ""


class SignalNode(BaseModel):
    type: str = ""
    description: str = ""
    source: str = ""
    source_url: str = ""
    score: int = 0
    metadata: Dict[str, Any] = Field(default_factory=dict)


class UnifiedLead(BaseModel):
    id: str
    person: PersonNode
    account: AccountNode
    signals: List[SignalNode] = Field(default_factory=list)
    source_pipeline: str = "pipeline3"
    intent_score: int = 0
    fit_score: int = 0
    revenue_score: int = 0
    meeting_probability: int = 0
    recommended_action: str = ""
    raw: Dict[str, Any] = Field(default_factory=dict)
