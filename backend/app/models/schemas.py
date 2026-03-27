"""Schemas Pydantic — RAG Forense v2"""
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
from datetime import datetime
from enum import Enum


class RiskLevel(str, Enum):
    HIGH = "high"; MEDIUM = "medium"; LOW = "low"; NONE = "none"


class DocumentType(str, Enum):
    CONTRACT = "contract"; SOP = "sop"; POLICY = "policy"
    NORM = "norm"; JURISPRUDENCE = "jurisprudence"; FINANCIAL = "financial"


class AgentType(str, Enum):
    ORCHESTRATOR = "AGENT-ORC"; JURIDICO = "AGENT-JUR"
    FINANCEIRO = "AGENT-FIN"; COMPLIANCE = "AGENT-COM"
    SAUDE = "AGENT-SAU"; VALIDADOR = "AGENT-VAL"


class AgentEvent(BaseModel):
    agent: AgentType
    event: str
    started_at: datetime
    ended_at: Optional[datetime] = None
    duration_ms: Optional[int] = None
    fragments_found: int = 0
    detail: Optional[str] = None


class SourceFragment(BaseModel):
    fragment_id: str; document_id: str; document_name: str
    document_type: DocumentType; page_number: Optional[int] = None
    section: Optional[str] = None; text: str
    relevance_score: float = Field(ge=0.0, le=1.0)
    agent_source: Optional[AgentType] = None


class ViolationFound(BaseModel):
    violation_id: str; clause_reference: str; clause_text: str
    violation_description: str; severity: RiskLevel
    legal_basis: Optional[str] = None; recommendation: Optional[str] = None
    supporting_fragments: List[str] = []; agent_source: Optional[AgentType] = None


class ConflictFound(BaseModel):
    conflict_id: str; description: str
    agent_a: AgentType; claim_a: str; source_a: str
    agent_b: AgentType; claim_b: str; source_b: str
    resolution: str


class RAGMetrics(BaseModel):
    confidence_score: float = Field(ge=0.0, le=1.0)
    faithfulness_score: float = Field(ge=0.0, le=1.0)
    context_relevance_score: float = Field(ge=0.0, le=1.0)
    answer_relevance_score: float = Field(ge=0.0, le=1.0)
    hallucination_risk: RiskLevel; chunks_retrieved: int
    chunks_used: int; latency_ms: int
    agents_activated: List[AgentType] = []


class SafetyResult(BaseModel):
    is_safe: bool; blocked_categories: List[str] = []; message: Optional[str] = None


class QueryRequest(BaseModel):
    query: str = Field(min_length=10, max_length=2000)
    document_ids: Optional[List[str]] = None
    active_agents: Optional[List[AgentType]] = None
    language: str = "pt-BR"


class QueryResponse(BaseModel):
    query_id: str; query: str; answer: str
    violations_found: List[ViolationFound] = []
    conflicts_found: List[ConflictFound] = []
    source_fragments: List[SourceFragment] = []
    agent_timeline: List[AgentEvent] = []
    metrics: RAGMetrics; safety_input: SafetyResult
    safety_output: SafetyResult; rejected: bool = False
    rejection_reason: Optional[str] = None
    timestamp: datetime; processing_time_ms: int


class MeetingValidationRequest(BaseModel):
    transcript: str = Field(min_length=50, max_length=20000)
    meeting_title: Optional[str] = None
    participants: Optional[List[str]] = None
    meeting_date: Optional[str] = None


class MeetingValidationResponse(BaseModel):
    query_id: str; meeting_title: Optional[str]
    summary: str; policy_violations: List[ViolationFound] = []
    decisions_analyzed: List[Dict[str, Any]] = []
    overall_compliance: str
    source_fragments: List[SourceFragment] = []
    agent_timeline: List[AgentEvent] = []
    metrics: RAGMetrics; timestamp: datetime


class BenchmarkRequest(BaseModel):
    query: str = Field(min_length=10, max_length=2000)


class BenchmarkResponse(BaseModel):
    query: str
    single_agent: QueryResponse
    multi_agent: QueryResponse
    comparison: Dict[str, Any]


class ProactiveAlert(BaseModel):
    alert_id: str; document_id: str; document_name: str
    violations_count: int; risk_level: RiskLevel
    violations: List[ViolationFound] = []
    created_at: datetime; status: str = "new"


class DocumentUploadResponse(BaseModel):
    document_id: str; document_name: str; document_type: DocumentType
    pages_extracted: int; chunks_created: int; status: str
    timestamp: datetime; proactive_alert_id: Optional[str] = None


class MetricsSummary(BaseModel):
    total_queries: int; avg_confidence: float; avg_latency_ms: float
    rejection_rate: float; violations_detected: int
    agents_usage: Dict[str, int] = {}
    top_violation_types: List[Dict[str, Any]] = []
    queries_last_24h: int; proactive_alerts_total: int = 0
