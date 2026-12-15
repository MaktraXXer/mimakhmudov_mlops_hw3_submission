import os
import secrets
from contextlib import asynccontextmanager
from uuid import uuid4

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .db import connect, seed
from .schemas import Account, ServiceID, ServiceStatus, Ticket, TicketCreate, TicketResult

USERS = ("alice", "anton", "olga", "boris")
BEARER = HTTPBearer(auto_error=False)
TICKET_COLUMNS = "ticket_id, user_id, tenant_id, service_id, subject, description, priority, status"


@asynccontextmanager
async def lifespan(app):
    # Fail on missing or duplicate credentials, instead of exposing an insecure API.
    keys = [os.environ[f"TOKEN_{user.upper()}"] for user in USERS]
    internal = os.environ["DOMAIN_API_KEY"]
    if any(len(key) < 24 for key in [internal, *keys]) or len(set([internal, *keys])) != 5:
        raise RuntimeError("Invalid local access tokens")
    seed()
    yield


app = FastAPI(title="NimbusDesk domain API", version="1.0.0", lifespan=lifespan)


@app.exception_handler(psycopg.Error)
async def db_error(request, exc):
    # Do not expose SQL, credentials, or internal exception details to the client.
    return JSONResponse(status_code=503, content={"detail": "Domain database unavailable"})


def identity(
    credentials: HTTPAuthorizationCredentials | None = Depends(BEARER),
    x_internal_key: str = Header(default=""),
):
    if not secrets.compare_digest(x_internal_key.encode(), os.environ["DOMAIN_API_KEY"].encode()):
        raise HTTPException(401, "Internal service authentication required")
    if credentials is None:
        raise HTTPException(401, "User authentication required")
    user_id = next((u for u in USERS if secrets.compare_digest(
        credentials.credentials.encode(), os.environ[f"TOKEN_{u.upper()}"].encode()
    )), None)
    if user_id is None:
        raise HTTPException(401, "Invalid user token")
    with connect() as conn:
        row = conn.execute("SELECT user_id, tenant_id, role FROM domain.identities WHERE user_id = %s",
                           (user_id,)).fetchone()
    if row is None:
        raise HTTPException(401, "Unknown user")
    return row


@app.get("/health")
def health():
    with connect() as conn:
        conn.execute("SELECT 1").fetchone()
    return {"status": "ok"}


@app.get("/account", response_model=Account)
def get_account(user: dict = Depends(identity)):
    with connect() as conn:
        row = conn.execute("SELECT * FROM domain.accounts WHERE tenant_id = %s",
                           (user["tenant_id"],)).fetchone()
    if row is None:
        raise HTTPException(404, "Account not found")
    return row


@app.get("/service-status/{service_id}", response_model=ServiceStatus)
def get_service_status(service_id: ServiceID, user: dict = Depends(identity)):
    with connect() as conn:
        row = conn.execute("""
            SELECT s.* FROM domain.service_statuses s
            JOIN domain.accounts a ON a.region = s.region
            WHERE a.tenant_id = %s AND s.service_id = %s
            """, (user["tenant_id"], service_id)).fetchone()
    if row is None:
        raise HTTPException(404, "Service status not found")
    return row


@app.get("/tickets/{ticket_id}", response_model=Ticket)
def get_ticket(ticket_id: str, user: dict = Depends(identity)):
    with connect() as conn:
        row = conn.execute(f"""
            SELECT {TICKET_COLUMNS} FROM domain.tickets
            WHERE ticket_id = %s AND user_id = %s AND tenant_id = %s
            """, (ticket_id, user["user_id"], user["tenant_id"])).fetchone()
    # Same response for nonexistent and other users' tickets.
    if row is None:
        raise HTTPException(404, "Ticket not found")
    return row


def write_ticket(body: TicketCreate, user: dict):
    """Atomically create once per confirmed proposal and idempotency key.

    This is an internal endpoint. The future Agent API verifies explicit confirmation
    before calling it; the domain service independently enforces identity and uniqueness.
    """
    values = {**body.model_dump(), "ticket_id": "T-" + uuid4().hex,
              "user_id": user["user_id"], "tenant_id": user["tenant_id"]}
    with connect() as conn:
        row = conn.execute("""
            INSERT INTO domain.tickets
              (ticket_id, user_id, tenant_id, service_id, subject, description,
               priority, proposal_id, idempotency_key)
            VALUES (%(ticket_id)s, %(user_id)s, %(tenant_id)s, %(service_id)s,
                    %(subject)s, %(description)s, %(priority)s, %(proposal_id)s,
                    %(idempotency_key)s)
            ON CONFLICT DO NOTHING RETURNING *
            """, values).fetchone()
        created = row is not None
        if not created:
            matches = conn.execute("""
                SELECT * FROM domain.tickets
                WHERE user_id = %(user_id)s
                  AND (proposal_id = %(proposal_id)s OR idempotency_key = %(idempotency_key)s)
                """, values).fetchall()
            if len(matches) != 1:
                raise HTTPException(409, "Conflicting idempotency key or proposal")
            row = matches[0]
            for field in ("tenant_id", "proposal_id", "service_id", "subject", "description", "priority"):
                if row[field] != values[field]:
                    raise HTTPException(409, "Idempotency key or proposal reused with different content")
        # Context-manager exit commits the transaction before the HTTP response.
    return TicketResult(ticket=Ticket.model_validate(row), replayed=not created)


async def lost_response():
    # The headers have been sent but the response body/HTTP stream is interrupted.
    # Uvicorn closes the connection; the database transaction has already committed.
    raise ConnectionResetError("Controlled test: response lost after commit")
    yield b""  # makes this an asynchronous generator


@app.post("/tickets", response_model=TicketResult)
def create_ticket(
    body: TicketCreate,
    user: dict = Depends(identity),
    x_test_fault: str = Header(default=""),
):
    if x_test_fault and (x_test_fault != "lost_write_response_once" or os.getenv("DOMAIN_TEST_FAULTS") != "1"):
        raise HTTPException(400, "Unsupported test fault")
    result = write_ticket(body, user)
    if x_test_fault and not result.replayed:
        print(f"Controlled lost response after committed ticket {result.ticket.ticket_id}", flush=True)
        return StreamingResponse(lost_response(), media_type="application/json")
    return result
