"""MEMORA connector API routes."""
from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional

from backend.connectors.manager import ConnectorManager

router = APIRouter(prefix="/api/v1/connectors", tags=["connectors"])

# Global connector manager instance
_connectors: Optional[ConnectorManager] = None


def get_connector_manager() -> ConnectorManager:
    global _connectors
    if _connectors is None:
        _connectors = ConnectorManager()
    return _connectors


class GmailConfig(BaseModel):
    email: str
    app_password: str
    folder: str = "INBOX"
    unread_only: bool = False
    limit: int = 50


class CalendarConfig(BaseModel):
    days_back: int = 30
    days_forward: int = 30


class NotesConfig(BaseModel):
    notebook: Optional[str] = None
    days_back: int = 365
    limit: int = 50


class ConnectorRunRequest(BaseModel):
    gmail: Optional[GmailConfig] = None
    calendar: Optional[CalendarConfig] = None
    notes: Optional[NotesConfig] = None


@router.get("/status")
def get_connector_status():
    """Get connector status and last run times."""
    mgr = get_connector_manager()
    return mgr.get_stats()


def _configure(request: ConnectorRunRequest) -> ConnectorManager:
    mgr = get_connector_manager()
    if request.gmail:
        mgr.config.gmail_email = request.gmail.email
        mgr.config.gmail_app_password = request.gmail.app_password
        mgr.config.gmail_folder = request.gmail.folder
        mgr.config.gmail_unread_only = request.gmail.unread_only
        mgr.config.gmail_limit = request.gmail.limit
        mgr._gmail = None  # rebuild with the new credentials
    if request.calendar:
        mgr.config.calendar_days_back = request.calendar.days_back
        mgr.config.calendar_days_forward = request.calendar.days_forward
        mgr._calendar = None
    if request.notes:
        mgr.config.notes_notebook = request.notes.notebook
        mgr.config.notes_days_back = request.notes.days_back
        mgr.config.notes_limit = request.notes.limit
        mgr._notes = None
    mgr.config.enabled = True
    return mgr


def _forget_secrets(mgr: ConnectorManager) -> None:
    """Don't keep the Gmail app password in memory between requests."""
    mgr.config.gmail_app_password = None
    if mgr._gmail is not None:
        try:
            mgr._gmail.disconnect()
        except Exception:
            pass
        mgr._gmail = None


@router.post("/run")
def run_connectors(request: ConnectorRunRequest):
    """Fetch from connectors and report counts (nothing is stored)."""
    mgr = _configure(request)
    try:
        return {"success": True, "results": mgr.run_all()}
    finally:
        _forget_secrets(mgr)


@router.post("/ingest")
def ingest_from_connectors(request: ConnectorRunRequest):
    """Fetch from connectors and queue every item for ingestion."""
    mgr = _configure(request)
    try:
        return {"success": True, **mgr.ingest_from_connectors()}
    finally:
        _forget_secrets(mgr)
