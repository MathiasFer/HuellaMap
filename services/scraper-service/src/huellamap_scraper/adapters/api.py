"""Administration of the collections. Only an administrator, and only counts and times: the posts are never served from here."""
import os
from datetime import date, datetime, timezone
from functools import lru_cache
from typing import Annotated, Literal
from uuid import UUID

import jwt
import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from ..config import Settings
from ..domain.coverage import EARLIEST, WINDOW, missed, pending_from
from .postgres import connect
from .postgres.repositories import PostgresCheckpoints, PostgresRuns, status
from .source_file import load

app = FastAPI(title="HuellaMap Scraper", version="1.1.0",
              description="Recolección a pedido de un administrador. No expone publicaciones.")
bearer = HTTPBearer(auto_error=False)
HISTORY = 10


class Run(BaseModel):
    runId: UUID
    state: Literal["REQUESTED", "RUNNING", "COMPLETED", "FAILED", "INTERRUPTED"]
    reason: str | None
    requestedAt: datetime
    startedAt: datetime | None
    finishedAt: datetime | None
    sourcesTotal: int
    sourcesDone: int
    postsFound: int
    postsStored: int
    failures: int


class Interval(BaseModel):
    since: datetime
    until: datetime


class Status(BaseModel):
    posts: int
    pendingImages: int
    pendingEvents: int
    oldestPendingEvent: datetime | None
    sources: int
    sourcesNeverRead: int
    earliestDate: datetime
    windowHours: int
    overlapMinutes: int
    pending: Interval | None
    missed: Interval | None
    active: Run | None
    recent: list[Run]


@lru_cache
def get_keys():
    return jwt.PyJWKClient(os.environ.get("OIDC_JWKS_URI") or f"{os.environ['OIDC_ISSUER_URI']}/protocol/openid-connect/certs", timeout=5)


def administrator(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)], keys=Depends(get_keys)) -> UUID:
    """The same checks as Reports: signature, issuer, audience, expiry, UUID subject and realm role."""
    if credentials is None:
        raise HTTPException(401, "Inicia sesión para continuar", {"WWW-Authenticate": "Bearer"})
    try:
        key = keys.get_signing_key_from_jwt(credentials.credentials).key
        claims = jwt.decode(credentials.credentials, key, algorithms=["RS256"], issuer=os.environ["OIDC_ISSUER_URI"],
                            audience=os.environ["OIDC_AUDIENCE"], options={"require": ["exp", "iss", "aud", "sub"]})
        subject = UUID(claims["sub"])
    except jwt.PyJWKClientConnectionError:
        raise HTTPException(503, "No se pudo comprobar la sesión") from None
    except (jwt.PyJWTError, ValueError):
        raise HTTPException(401, "La sesión no es válida", {"WWW-Authenticate": "Bearer"}) from None
    access = claims.get("realm_access")
    if not isinstance(access, dict) or "ADMIN" not in (access.get("roles") or []):
        raise HTTPException(403, "Solo un administrador puede recolectar publicaciones")
    return subject


Administrator = Annotated[UUID, Depends(administrator)]


@app.exception_handler(psycopg.Error)
@app.exception_handler(OSError)
def unavailable(request: Request, error: Exception):
    return JSONResponse({"detail": "El servicio no está disponible"}, 503)  # the reason could show the connection data


def authorized() -> list[str]:
    return load(Settings.from_env().sources_file, date.today())[0]


@app.get("/health/live", summary="El proceso responde")
def live() -> dict:
    return {"status": "UP"}


@app.get("/health/ready", summary="La base de datos responde y está migrada", responses={503: {"description": "No disponible"}})
def ready(response: Response) -> dict:
    try:
        with connect(os.environ["DATABASE_URL"]) as connection:
            status(connection), PostgresRuns(connection).recent(1)
    except Exception:
        response.status_code = 503
        return {"status": "DOWN"}
    return {"status": "UP"}


@app.get("/api/scraper/status", summary="Estado, intervalo pendiente y últimas recolecciones")
def scraper_status(_: Administrator) -> Status:
    settings, sources, now = Settings.from_env(), authorized(), datetime.now(timezone.utc)
    with connect(settings.database_url) as connection:
        counts, recent = status(connection), PostgresRuns(connection).recent(HISTORY)
        coverage = PostgresCheckpoints(connection).by_source()
    since = [pending_from(coverage.get(key), now, settings.overlap) for key in sources]
    gaps = [gap for key in sources if (gap := missed(coverage.get(key), now))]
    return Status(
        **counts, sources=len(sources), sourcesNeverRead=sum(key not in coverage for key in sources), earliestDate=EARLIEST,
        windowHours=int(WINDOW.total_seconds() // 3600), overlapMinutes=int(settings.overlap.total_seconds() // 60),
        pending=Interval(since=min(since), until=now) if since else None,
        missed=Interval(since=min(gap[0] for gap in gaps), until=max(gap[1] for gap in gaps)) if gaps else None,
        active=next((run for run in recent if run["finishedAt"] is None), None), recent=recent)


@app.post("/api/scraper/collections", status_code=202, summary="Pide una recolección de lo que falta leer",
          responses={409: {"description": "Ya hay una recolección activa, o no hay fuentes autorizadas"}})
def start(administrator_id: Administrator) -> Run:
    if not authorized():
        raise HTTPException(409, "No hay fuentes autorizadas para leer")
    with connect(os.environ["DATABASE_URL"]) as connection:
        run = PostgresRuns(connection).request(administrator_id)
    if run is None:
        raise HTTPException(409, "Ya hay una recolección en curso")
    return run
