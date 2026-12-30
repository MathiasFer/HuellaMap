"""Internal API. It only gives state: the posts are never served from here."""
import os

from fastapi import FastAPI, Response

from .postgres import connect
from .postgres.repositories import status

app = FastAPI(title="HuellaMap Scraper", version="1.0.0", description="Estado del recolector. No expone publicaciones.")


@app.get("/health/live", summary="El proceso responde")
def live() -> dict:
    return {"status": "UP"}


def _status() -> dict | None:
    try:
        with connect(os.environ["DATABASE_URL"]) as connection:
            return status(connection)
    except Exception:  # the reason could show the connection data
        return None


@app.get("/health/ready", summary="La base de datos responde y está migrada", responses={503: {"description": "No disponible"}})
def ready(response: Response) -> dict:
    if _status() is None:
        response.status_code = 503
        return {"status": "DOWN"}
    return {"status": "UP"}


@app.get("/api/scraper/status", summary="Cantidades y fechas del recolector", responses={503: {"description": "No disponible"}})
def scraper_status(response: Response) -> dict:
    current = _status()
    if current is None:
        response.status_code = 503
        return {"status": "DOWN"}
    return current
