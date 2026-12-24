from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime
from app.schemas.diagnosis import DiagnosisReport


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    prioritized_candidate_ids: list[str] = Field(min_length=1,max_length=3)
    evidence_ids: list[str] = Field(min_length=1,max_length=12)
    next_check_ids: list[str] = Field(min_length=1,max_length=3)


class AIReport(BaseModel):
    id: UUID | None = None
    mode: Literal["ai_assisted","deterministic_fallback"]
    reason: str
    source: DiagnosisReport
    selection: Selection | None = None
    checks: list[str] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)
    versions: dict[str,str] = Field(default_factory=dict)
    runtime: str | None = None
    model: str | None = None
    digest: str | None = None
    fingerprint: str | None = None
    created_at: AwareDatetime | None = None
