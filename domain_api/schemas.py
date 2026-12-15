from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

ServiceID = Literal["upload", "auth", "search"]
Priority = Literal["P1", "P2", "P3"]
Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
Subject = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class Account(BaseModel):
    tenant_id: str
    name: str
    plan: str
    region: str
    storage_used_gib: float
    storage_limit_gib: float


class ServiceStatus(BaseModel):
    service_id: ServiceID
    region: str
    status: Literal["operational", "degraded", "outage"]
    incident_id: str | None
    description: str


class Ticket(BaseModel):
    ticket_id: str
    user_id: str
    tenant_id: str
    service_id: ServiceID
    subject: str
    description: str
    priority: Priority
    status: str


class TicketCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    service_id: ServiceID
    subject: Subject
    description: Description
    priority: Priority
    proposal_id: Identifier
    idempotency_key: Identifier


class TicketResult(BaseModel):
    ticket: Ticket
    replayed: bool
