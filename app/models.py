"""Data contracts and the application's status transition rules."""

from enum import Enum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator


class Status(str, Enum):
    SAVED = "saved"
    APPLIED = "applied"
    SCREENING = "screening"
    INTERVIEW = "interview"
    OFFER = "offer"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


ALLOWED_TRANSITIONS: dict[Status, set[Status]] = {
    Status.SAVED: {Status.APPLIED, Status.WITHDRAWN},
    Status.APPLIED: {Status.SCREENING, Status.INTERVIEW, Status.OFFER, Status.REJECTED, Status.WITHDRAWN},
    Status.SCREENING: {Status.INTERVIEW, Status.OFFER, Status.REJECTED, Status.WITHDRAWN},
    Status.INTERVIEW: {Status.OFFER, Status.REJECTED, Status.WITHDRAWN},
    Status.OFFER: {Status.ACCEPTED, Status.REJECTED, Status.WITHDRAWN},
    Status.ACCEPTED: set(),
    Status.REJECTED: set(),
    Status.WITHDRAWN: set(),
}

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
NotesText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


class ApplicationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company: ShortText = Field(examples=["Example Labs"])
    role: ShortText = Field(examples=["Backend Developer"])
    location: ShortText | None = Field(default=None, examples=["Hyderabad"])
    notes: NotesText | None = None


class ApplicationPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company: ShortText | None = None
    role: ShortText | None = None
    location: ShortText | None = None
    notes: NotesText | None = None

    @field_validator("company", "role")
    @classmethod
    def required_fields_cannot_be_nulled(cls, value: str | None) -> str:
        # A missing field isn't validated; an explicit null is invalid.
        if value is None:
            raise ValueError("company and role cannot be null")
        return value


class Application(ApplicationCreate):
    id: int
    status: Status
    created_at: str
    updated_at: str


class StatusChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Status


class StatusEvent(BaseModel):
    id: int
    application_id: int
    previous_status: Status | None
    new_status: Status
    changed_at: str


class ApplicationPage(BaseModel):
    items: list[Application]
    total: int
    limit: int
    offset: int



class ApplicationSummary(BaseModel):
    total: int
    by_status: dict[Status, int]
