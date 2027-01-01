# Job Application Tracker API

[![API tests](https://github.com/coolercall3/job-application-tracker-api/actions/workflows/tests.yml/badge.svg)](https://github.com/coolercall3/job-application-tracker-api/actions/workflows/tests.yml)

A small, local REST service for recording job applications, moving them through a realistic hiring workflow, and inspecting the history of those changes. It demonstrates Python backend development, request validation, relational modeling, and integration testing. It does **not** apply to jobs or send emails.

## Features

- Create, read, update and delete application records.
- Track the lifecycle from saved to applied, screening, interview and offer.
- Enforce valid status transitions and preserve an ordered history with UTC timestamps.
- Filter by status and company; search by company or role; paginate results.
- Get a dashboard-ready count of applications by current lifecycle status.
- Persist records in SQLite without running a separate database server.
- Interactive OpenAPI/Swagger documentation and automatic body/query validation.

## Quick start

Requires Python 3.10 or later. Run these commands from the repository root:

```sh
python -m venv .venv
```

Activate the virtual environment:

```sh
# macOS / Linux
source .venv/bin/activate
# Windows (PowerShell)
.venv\Scripts\Activate.ps1
```

Install dependencies and start the API:

```sh
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000/docs> to explore the API and execute requests. The alternative ReDoc interface is at <http://127.0.0.1:8000/redoc>.

The service creates `data/tracker.sqlite3` on its first startup. Set `TRACKER_DB_PATH` to choose another file location. No credentials, external APIs or network services are required. The default Uvicorn bind address is localhost; this is a local learning project, not a hardened public service.

## API reference

| Method | Path | Purpose | Success |
| --- | --- | --- | --- |
| GET | `/health` | Basic service availability | 200 |
| POST | `/applications` | Create an application with `saved` status | 201 |
| GET | `/applications` | List, filter, search and paginate | 200 |
| GET | `/applications/summary` | Total applications and counts by current status | 200 |
| GET | `/applications/{id}` | Fetch one application | 200 |
| PATCH | `/applications/{id}` | Edit company, role, location or notes | 200 |
| PATCH | `/applications/{id}/status` | Advance the status | 200 |
| GET | `/applications/{id}/history` | Fetch status events | 200 |
| DELETE | `/applications/{id}` | Delete a record and its history | 204 |

Listing parameters:

- `status`: one of the lifecycle values below.
- `company`: partial, case-insensitive company match (SQLite's built-in `lower` provides ASCII case folding).
- `q`: literal substring search in company/role (not an SQL wildcard).
- `limit`: 1–100, default 20; `offset`: nonnegative, default 0. Items are ordered newest first, then by descending ID. `total` counts all records matching the filters, not just the current page.

### Status summary

`GET /applications/summary` gives a snapshot of all current application statuses, including zero counts for categories with no applications. It counts records, not historical status events; after an application moves or is deleted the totals reflect the new state. No listing filters or pagination apply to this endpoint.

```json
{"total":3,"by_status":{"saved":1,"applied":0,"screening":0,"interview":1,"offer":0,"accepted":0,"rejected":0,"withdrawn":1}}
```

The repository uses one SQL `GROUP BY` query, then fills missing statuses with zero. The fixed route is registered before the dynamic application ID route.

### Example workflow (fictional data)

The commands use `curl` in a POSIX shell; use the Swagger UI for the equivalent requests on other platforms.

```sh
curl -i -X POST http://127.0.0.1:8000/applications \
  -H 'Content-Type: application/json' \
  -d '{"company":"Example Labs","role":"Backend Engineer","location":"Hyderabad","notes":"Review job description"}'
```

The response returns status `201 Created`, a resource ID, and a `Location` header. Example response (timestamps illustrative):

```json
{
  "company": "Example Labs",
  "role": "Backend Engineer",
  "location": "Hyderabad",
  "notes": "Review job description",
  "id": 1,
  "status": "saved",
  "created_at": "2026-01-01T10:00:00.000000+00:00",
  "updated_at": "2026-01-01T10:00:00.000000+00:00"
}
```

Using the returned ID (replace `1` if different):

```sh
curl -X PATCH http://127.0.0.1:8000/applications/1/status \
  -H 'Content-Type: application/json' -d '{"status":"applied"}'

curl -X PATCH http://127.0.0.1:8000/applications/1 \
  -H 'Content-Type: application/json' -d '{"notes":"Waiting for recruiter feedback"}'

curl 'http://127.0.0.1:8000/applications?status=applied&company=example&limit=5'

curl http://127.0.0.1:8000/applications/summary

curl http://127.0.0.1:8000/applications/1/history

curl -i -X DELETE http://127.0.0.1:8000/applications/1
```

### State transitions

| Current status | Allowed next statuses |
| --- | --- |
| `saved` | `applied`, `withdrawn` |
| `applied` | `screening`, `interview`, `offer`, `rejected`, `withdrawn` |
| `screening` | `interview`, `offer`, `rejected`, `withdrawn` |
| `interview` | `offer`, `rejected`, `withdrawn` |
| `offer` | `accepted`, `rejected`, `withdrawn` |
| `accepted`, `rejected`, `withdrawn` | Terminal states |

Setting the existing status again is idempotent: it returns the record without generating a duplicate history event. Invalid transitions return `409 Conflict`. Missing records return `404 Not Found`; invalid input (e.g., blank company, missing role, null role on edit, unknown status, extra request fields) returns `422 Unprocessable Content`.

## Architecture

```text
Client / Swagger UI
        |
        v
FastAPI routes + Pydantic request/response models
        |
        v
Repository / lifecycle transition rules
        |
        v
SQLite: applications (1) --> status_events (many)
```

- `app/main.py` contains HTTP routes, response contracts, and domain error handlers; `create_app` supports test database injection.
- `app/models.py` contains schemas and the finite state machine.
- `app/database.py` implements parameterized SQL, SQLite connection management, and transactional persistence.
- `tests/test_api.py` covers the service at the HTTP boundary using the actual FastAPI application and temporary SQLite databases.

The current record and status event are updated in one transaction. `BEGIN IMMEDIATE` obtains a SQLite write reservation before checking the current state, reducing lost-update races. A status event's application ID uses a foreign key with cascade deletion; status values use database `CHECK` constraints. List and count run inside one read transaction. SQL values are parameterized, and PATCH uses an explicit column whitelist. The local database and environment files are excluded from Git.

## Tests

```sh
python -m unittest discover -v
```

GitHub Actions runs the same test command on Python 3.10 and 3.12 for pushes to `main` and pull requests. The workflow installs the declared dependencies and runs `pip check` before the tests; it uses temporary databases and read-only repository permissions.

Tests cover health and OpenAPI exposure, CRUD, input normalization and validation, optional field clearing, lifecycle/history, idempotent retries, invalid transitions, pagination and filters, current-status summary, literal search, SQL injection-like input, cascade deletion, and storage persistence across application restarts. Each test runs with a fresh database in a temporary directory; it never modifies the default database file.

## Design trade-offs and next steps

- **SQLite** simplifies local setup and supplies relational integrity. For a larger multi-user workload, migrate to PostgreSQL and add schema migrations.
- **State machine** is explicit and easy to test. Reopening terminal applications and recording interview rounds would need new domain rules.
- **Offset pagination** is straightforward, but concurrent insertions can shift later pages. A keyset cursor is a better fit for large datasets.
- **Local-only MVP:** authentication, per-user access control, rate limits, backups/recovery and deployment hardening are out of scope. Don't expose this service or database publicly with real personal data without implementing those controls.

## Interview preparation

Run the examples yourself and modify a few tests before discussing this project in an interview. Topics to practice:

1. Explain the difference between POST, GET, PATCH and DELETE and when the API returns 201, 204, 404, 409 or 422.
2. Sketch the two-table schema, the foreign key and why status updates and audit events are atomic.
3. Explain how parameterized SQL prevents SQL injection and why `instr` gives literal search semantics.
4. Walk through an invalid transition, an idempotent retry, a persistence test and an isolated test database.
5. Describe the SQLite, authentication and pagination limitations honestly; propose improvements without claiming they already exist.

## Development note

This portfolio MVP was created with AI-assisted development (OpenAI assistant). It is intended for hands-on study, review and extension; it should not be represented as independently authored work. All examples are fictional and no personal job-application data is included. Review and understand the code before referencing it in job applications or interviews.
