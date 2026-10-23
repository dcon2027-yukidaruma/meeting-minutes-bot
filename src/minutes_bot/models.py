from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


def utcnow() -> datetime:
    return datetime.now(UTC)


class Segment(BaseModel):
    id: str
    text: str
    start: str = ""
    end: str = ""
    speaker: str = "未確認"


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["status", "decision", "proposal", "pending", "assignment", "todo", "next"]
    topic: str
    content: str
    owner: str = "未確認"
    due: str = "未確認"
    evidence_ids: list[str] = Field(min_length=1)
    evidence_quote: str = Field(min_length=1)


class Extraction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    facts: list[Fact]


class Meeting(BaseModel):
    id: str
    request_id: str
    title: str
    starts_at: datetime
    agenda: str
    agenda_source_id: str = ""
    source_mode: Literal["meet", "audio", "text"]
    channel_id: int
    created_by: int
    created_via: Literal["discord", "web"] = "discord"
    status: str = "preparing"
    folder_id: str = ""
    agenda_file_id: str = ""
    template: str = ""
    meet_name: str = ""
    meet_url: str = ""
    conference_name: str = ""
    source_file_id: str = ""
    result_file_id: str = ""
    capture_ack: bool = False
    warning: str = ""
    error: str = ""
    attempts: int = 0
    due_at: datetime = Field(default_factory=utcnow)
    created_at: datetime = Field(default_factory=utcnow)


class AwaitingSource(Exception):
    """Expected: the meeting or its artifact is not ready yet."""


class QualityError(Exception):
    """Generation needs manual intervention; do not publish it as minutes."""
