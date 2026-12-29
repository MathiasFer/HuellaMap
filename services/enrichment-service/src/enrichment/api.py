"""Reads the records. Only an administrator, because they are not reviewed yet. It never changes them."""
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
from .domain import EnrichedPost, Status
from .ports import TransientFailure

app = FastAPI(title="HuellaMap Enrichment", version="1.0.0",
              description="Publicaciones analizadas, con el origen, la confianza y la evidencia de cada dato. No son reportes.")
bearer = HTTPBearer(auto_error=False)


class Page(BaseModel):
    items: list[EnrichedPost]
    total: int


@lru_cache
def get_store():
    return settings.store()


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
                            audience=os.environ.get("OIDC_AUDIENCE") or "enrichment-service",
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
def ready(store=Depends(get_store)) -> dict:
    store.page(None, 1, 0)
    return {"status": "UP"}


@app.get("/api/enrichment/posts", dependencies=[Depends(administrator)], summary="Publicaciones analizadas, por estado")
def posts(status: Status | None = None, limit: Annotated[int, Query(ge=1, le=100)] = 20, offset: Annotated[int, Query(ge=0, le=10000)] = 0,
          store=Depends(get_store)) -> Page:
    items, total = store.page(status, limit, offset)
    return Page(items=items, total=total)


@app.get("/api/enrichment/posts/{post_id}", dependencies=[Depends(administrator)], summary="Una publicación analizada")
def post(post_id: UUID, store=Depends(get_store)) -> EnrichedPost:
    found = store.get(post_id)
    if found is None:
        raise HTTPException(404, "No existe esa publicación")
    return found
