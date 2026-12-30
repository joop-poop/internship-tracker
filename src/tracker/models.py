"""Data types shared across the tracker."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Stage(str, Enum):
    """Where an application stands. Order matters: later stages outrank earlier ones."""

    APPLIED = "applied"
    ASSESSMENT = "assessment"  # online assessment, HireVue, take-home
    INTERVIEW = "interview"
    OFFER = "offer"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"

    @property
    def rank(self) -> int:
        return _RANK[self]

    @property
    def is_closed(self) -> bool:
        return self in (Stage.OFFER, Stage.REJECTED, Stage.WITHDRAWN)


_RANK = {
    Stage.APPLIED: 0,
    Stage.ASSESSMENT: 1,
    Stage.INTERVIEW: 2,
    Stage.OFFER: 3,
    Stage.REJECTED: 3,
    Stage.WITHDRAWN: 3,
}


@dataclass(frozen=True)
class Email:
    """One message pulled from Gmail."""

    id: str
    thread_id: str
    sender: str
    subject: str
    date: datetime
    body: str
    message_id_header: str = ""  # RFC 822 Message-ID, used to thread follow-up drafts


class Classification(BaseModel):
    """What Claude extracts from one email. This model is also the JSON schema Claude fills."""

    is_application_update: bool = Field(
        description=(
            "True only if this email is about one of the reader's own job or internship "
            "applications: a confirmation, assessment invite, interview request, offer, or "
            "rejection. False for newsletters, job alerts, ads, and networking mail."
        )
    )
    company: str | None = Field(
        default=None, description="Hiring company's common name, e.g. 'Jane Street'."
    )
    role: str | None = Field(
        default=None,
        description="Role title as written, e.g. 'Software Engineering Intern, Summer 2027'.",
    )
    stage: Stage | None = Field(default=None, description="Stage this email shows.")
    next_step: str | None = Field(
        default=None,
        description="What the reader needs to do next and any deadline, in one short sentence.",
    )
    deadline: str | None = Field(
        default=None, description="Deadline as an ISO date (YYYY-MM-DD) if the email names one."
    )


@dataclass
class Application:
    id: int
    company: str
    role: str
    stage: Stage
    applied_at: datetime
    updated_at: datetime
    first_response_at: datetime | None
    thread_id: str | None
    last_sender: str | None
    last_subject: str | None
    next_step: str | None
    deadline: str | None
    followup_drafted_at: datetime | None = None
    events: list[tuple[datetime, Stage]] = field(default_factory=list)

    @property
    def responded(self) -> bool:
        return self.first_response_at is not None
