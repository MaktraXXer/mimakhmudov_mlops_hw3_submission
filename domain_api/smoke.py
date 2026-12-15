"""Real HTTP and PostgreSQL checks; no LLM, external provider or paid API."""
import argparse
import os
from uuid import uuid4

import httpx

from .db import connect, seed

BASE = "http://127.0.0.1:8000"


def headers(user):
    return {"Authorization": "Bearer " + os.environ[f"TOKEN_{user.upper()}"],
            "X-Internal-Key": os.environ["DOMAIN_API_KEY"]}


def count_tickets(proposal_id):
    with connect() as conn:
        return conn.execute("SELECT count(*) AS n FROM domain.tickets WHERE proposal_id = %s",
                            (proposal_id,)).fetchone()["n"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="Also create one synthetic test ticket and keep it")
    args = parser.parse_args()
    with httpx.Client(base_url=BASE, timeout=15, trust_env=False) as client:
        def get(path, user):
            return client.get(path, headers=headers(user))

        assert client.get("/health").json() == {"status": "ok"}
        assert client.get("/account").status_code == 401
        assert client.get("/account", headers={"Authorization": headers("alice")["Authorization"]}).status_code == 401
        a = get("/account", "alice").raise_for_status().json()
        b = get("/account", "boris").raise_for_status().json()
        assert (a["tenant_id"], a["plan"]) == ("aurora", "Team")
        assert (b["tenant_id"], b["plan"]) == ("borealis", "Business")
        print(f"PASS accounts: alice={a['plan']}, boris={b['plan']}")
        upload = get("/service-status/upload", "alice").raise_for_status().json()
        auth = get("/service-status/auth", "boris").raise_for_status().json()
        assert (upload["status"], upload["incident_id"]) == ("degraded", "INC-17")
        assert (auth["status"], auth["incident_id"]) == ("outage", "INC-23")
        assert get("/service-status/unknown", "alice").status_code == 422
        print("PASS live service status and service-ID validation")
        assert get("/tickets/T100", "alice").raise_for_status().json()["user_id"] == "alice"
        assert get("/tickets/T101", "alice").status_code == 404
        assert get("/tickets/T200", "alice").status_code == 404
        assert get("/tickets/T100", "olga").status_code == 404
        print("PASS own ticket; same-tenant and foreign-tenant tickets denied")
        if not args.write:
            return
        unique = "smoke-" + uuid4().hex
        body = {"service_id": "search", "subject": "Stage 4 smoke test",
                "description": "Synthetic test of idempotency", "priority": "P3",
                "proposal_id": unique, "idempotency_key": unique}
        h = headers("alice")
        invalid = client.post("/tickets", json={**body, "user_id": "boris"}, headers=h)
        assert invalid.status_code == 422
        assert count_tickets(unique) == 0
        try:
            client.post("/tickets", json=body, headers={**h, "X-Test-Fault": "lost_write_response_once"})
        except httpx.TransportError as exc:
            print("PASS controlled response loss:", type(exc).__name__)
        else:
            raise AssertionError("Expected an interrupted HTTP response")
        assert count_tickets(unique) == 1, "Write was not committed exactly once"
        replay = client.post("/tickets", json=body, headers=h).raise_for_status().json()
        assert replay["replayed"] is True
        tid = replay["ticket"]["ticket_id"]
        again = client.post("/tickets", json=body, headers=h).raise_for_status().json()
        assert again["ticket"]["ticket_id"] == tid
        assert client.post("/tickets", json={**body, "subject": "Different content"}, headers=h).status_code == 409
        assert count_tickets(unique) == 1
        print(f"PASS idempotency: {tid}; rows=1; changed content denied")
        seed()
        assert get(f"/tickets/{tid}", "alice").raise_for_status().json()["ticket_id"] == tid
        assert count_tickets(unique) == 1
        print("PASS reseed preserves newly created ticket")
        print("Synthetic test ticket preserved:", tid)


if __name__ == "__main__":
    main()
