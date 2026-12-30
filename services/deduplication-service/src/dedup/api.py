"""Reads the assessments. Only an administrator. It never changes them: the decisions are taken in Reports."""
import os
from functools import lru_cache
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from . import settings
from .adapters.postgres import Index, connect
from .domain import Result
from .policy import Action
from .ports import TransientFailure

app = FastAPI(title="HuellaMap Deduplication", version="1.0.0",
              description="Comparación de publicaciones externas con los reportes. Propone; nunca une ni cambia reportes.")
bearer = HTTPBearer(auto_error=False)


class Page(BaseModel):
    items: list[dict]
    total: int


def get_index():
    with connect(settings.required("DATABASE_URL")) as db:
        yield Index(db, "", 0)


@lru_cache
def get_keys():
    issuer = settings.required("OIDC_ISSUER_URI")
    return jwt.PyJWKClient(os.environ.get("OIDC_JWKS_URI") or f"{issuer}/protocol/openid-connect/certs", timeout=5)


def administrator(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)], keys=Depends(get_keys)) -> None:
    """The same checks as Reports: signature, issuer, audience, expiry, UUID subject and realm role."""
    if credentials is None:
        raise HTTPException(401, "Inicia sesión para continuar", {"WWW-Authenticate": "Bearer"})
    try:
        key = keys.get_signing_key_from_jwt(credentials.credentials).key
        claims = jwt.decode(credentials.credentials, key, algorithms=["RS256"], issuer=settings.required("OIDC_ISSUER_URI"),
                            audience=os.environ.get("OIDC_AUDIENCE") or "deduplication-service",
                            options={"require": ["exp", "iss", "aud", "sub"]})
        UUID(claims["sub"])
    except jwt.PyJWKClientConnectionError:
        raise HTTPException(503, "No se pudo comprobar la sesión") from None
    except (jwt.PyJWTError, ValueError):
        raise HTTPException(401, "La sesión no es válida", {"WWW-Authenticate": "Bearer"}) from None
    access = claims.get("realm_access")
    if not isinstance(access, dict) or "ADMIN" not in (access.get("roles") or []):
        raise HTTPException(403, "No tienes permiso para ver estos datos")


@app.exception_handler(TransientFailure)
def unavailable(request: Request, error: TransientFailure):
    return JSONResponse({"detail": "El servicio no está disponible"}, 503)


@app.get("/health/live", summary="El proceso responde")
def live() -> dict:
    return {"status": "UP"}


@app.get("/health/ready", summary="La base de datos responde")
def ready(index=Depends(get_index)) -> dict:
    index.page(None, None, 1, 0)
    return {"status": "UP"}


@app.get("/api/deduplication/assessments", dependencies=[Depends(administrator)], summary="Última evaluación de cada publicación")
def assessments(recommendation: Action | None = None, result: Result | None = None, limit: Annotated[int, Query(ge=1, le=100)] = 20,
                offset: Annotated[int, Query(ge=0, le=10000)] = 0, index=Depends(get_index)) -> Page:
    items, total = index.page(recommendation, result, limit, offset)
    return Page(items=items, total=total)


@app.get("/api/deduplication/assessments/{post_id}", dependencies=[Depends(administrator)], summary="Última evaluación de una publicación")
def assessment(post_id: UUID, index=Depends(get_index)) -> dict:
    event = index.last_event(post_id)
    if event is None:
        raise HTTPException(404, "No existe esa evaluación")
    return event["payload"]
