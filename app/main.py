"""Kailash Automobiles shop site."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

APP_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))

app = FastAPI(title="Kailash Automobiles")
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

from .routes import kailash, pages  # noqa: E402  templates must exist first

app.include_router(kailash.router)
app.include_router(pages.router)
