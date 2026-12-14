from typing import Any, List, Literal
from typing_extensions import TypedDict
from pydantic import BaseModel, Field
from langchain_core.documents import Document

class RouteDecision(BaseModel):
    route: Literal["kb", "casual", "out_of_scope"] = Field(
        description="kb for in-workspace questions, casual for social messages, otherwise out_of_scope"
    )

class EvidenceGrade(BaseModel):
    grade: Literal["good", "weak", "out_of_scope"] = Field(
        description="Whether evidence supports an in-scope answer"
    )

class AgentState(TypedDict):
    question: str
    current_query: str
    workspace_id: str
    tenant_id: str
    workspace_profile: dict[str, Any]
    kb_docs: List[Document]
    kb_grade: str
    answer: str
    source_used: str
    trace: List[str]
    citations: List[dict]
