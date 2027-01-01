"""HTTP API for tracking fictional job applications locally."""

import os
from contextlib import asynccontextmanager
from pathlib import Path as FilePath
from typing import Annotated

from fastapi import FastAPI, Path, Query, Request, Response, status
from fastapi.responses import JSONResponse

from app.database import InvalidTransitionError, NotFoundError, Repository
from app.models import Application, ApplicationCreate, ApplicationPage, ApplicationPatch, ApplicationSummary, Status, StatusChange, StatusEvent

ApplicationID = Annotated[int, Path(ge=1)]


def create_app(database_path: FilePath | str | None = None) -> FastAPI:
    repository = Repository(database_path or os.getenv("TRACKER_DB_PATH", "data/tracker.sqlite3"))

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        repository.initialize()
        yield

    api = FastAPI(
        title="Job Application Tracker",
        description="A local portfolio API for recording applications and auditing status transitions.",
        version="0.1.0",
        lifespan=lifespan,
    )

    @api.exception_handler(NotFoundError)
    async def handle_not_found(_: Request, error: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(error)})

    @api.exception_handler(InvalidTransitionError)
    async def handle_invalid_transition(_: Request, error: InvalidTransitionError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(error)})

    @api.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @api.post("/applications", response_model=Application, status_code=status.HTTP_201_CREATED, tags=["applications"])
    def create_application(payload: ApplicationCreate, response: Response):
        result = repository.create(payload.model_dump())
        response.headers["Location"] = f"/applications/{result['id']}"
        return result

    @api.get("/applications", response_model=ApplicationPage, tags=["applications"])
    def list_applications(
        status: Status | None = None,
        company: Annotated[str | None, Query(min_length=1, max_length=120)] = None,
        q: Annotated[str | None, Query(min_length=1, max_length=120)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0)] = 0,
    ):
        return repository.list(status, company, q, limit, offset)

    @api.get("/applications/summary", response_model=ApplicationSummary, tags=["applications"])
    def summarize_applications():
        return repository.summary()

    @api.get("/applications/{application_id}", response_model=Application, tags=["applications"])
    def get_application(application_id: ApplicationID):
        return repository.get(application_id)

    @api.patch("/applications/{application_id}", response_model=Application, tags=["applications"])
    def update_application(application_id: ApplicationID, payload: ApplicationPatch):
        return repository.update(application_id, payload.model_dump(exclude_unset=True))

    @api.patch("/applications/{application_id}/status", response_model=Application, tags=["status"])
    def update_status(application_id: ApplicationID, payload: StatusChange):
        return repository.transition(application_id, payload.status)

    @api.get("/applications/{application_id}/history", response_model=list[StatusEvent], tags=["status"])
    def get_status_history(application_id: ApplicationID):
        return repository.history(application_id)

    @api.delete("/applications/{application_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["applications"])
    def delete_application(application_id: ApplicationID) -> Response:
        repository.delete(application_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    return api


app = create_app()
