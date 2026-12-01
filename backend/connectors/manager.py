"""Connector orchestration and scheduling for MEMORA."""
import logging
import os

from backend.utils import utcnow
import time
from datetime import datetime
from typing import Optional
from dataclasses import dataclass

from backend.connectors.gmail import GmailConnector
from backend.connectors.calendar import CalendarConnector
from backend.connectors.notes import AppleNotesConnector

logger = logging.getLogger(__name__)


@dataclass
class ConnectorConfig:
    """Configuration for a connector."""
    enabled: bool = False
    # Gmail
    gmail_email: Optional[str] = None
    gmail_app_password: Optional[str] = None
    gmail_folder: str = "INBOX"
    gmail_unread_only: bool = False
    gmail_limit: int = 50
    # Calendar
    calendar_days_back: int = 30
    calendar_days_forward: int = 30
    # Notes
    notes_notebook: Optional[str] = None
    notes_days_back: int = 365
    notes_limit: int = 50


class ConnectorManager:
    """Manage all connectors and their runs."""

    def __init__(self, config: Optional[ConnectorConfig] = None):
        self.config = config or ConnectorConfig()
        self._gmail: Optional[GmailConnector] = None
        self._calendar: Optional[CalendarConnector] = None
        self._notes: Optional[AppleNotesConnector] = None
        self._last_run_times: dict[str, datetime] = {}
        self._stats: dict[str, dict] = {}

    def get_gmail(self) -> Optional[GmailConnector]:
        if not self.config.enabled or not self.config.gmail_email:
            return None
        if self._gmail is None:
            self._gmail = GmailConnector(
                self.config.gmail_email,
                self.config.gmail_app_password or "",
            )
        return self._gmail

    def get_calendar(self) -> Optional[CalendarConnector]:
        if not self.config.enabled:
            return None
        if self._calendar is None:
            self._calendar = CalendarConnector(
                self.config.calendar_days_back,
                self.config.calendar_days_forward,
            )
        return self._calendar

    def get_notes(self) -> Optional[AppleNotesConnector]:
        if not self.config.enabled:
            return None
        if self._notes is None:
            self._notes = AppleNotesConnector(
                self.config.notes_notebook,
                self.config.notes_days_back,
            )
        return self._notes

    def fetch_all(self) -> tuple[dict[str, list[dict]], dict[str, dict]]:
        """Fetch from every enabled connector once. Returns (items by source, run stats)."""
        sources = (
            ("gmail", self.get_gmail, lambda c: c.fetch(limit=self.config.gmail_limit, folder=self.config.gmail_folder,
                                                       unread_only=self.config.gmail_unread_only)),
            ("calendar", self.get_calendar, lambda c: c.fetch()),
            ("notes", self.get_notes, lambda c: c.fetch(limit=self.config.notes_limit)),
        )
        items_by_source: dict[str, list[dict]] = {}
        results: dict[str, dict] = {}
        for name, getter, fetch in sources:
            connector = getter()
            if not connector:
                continue
            t0 = time.time()
            try:
                items = fetch(connector) or []
                status = "success" if items else "empty"
            except Exception as e:  # one broken connector must not stop the others
                logger.warning("Connector %s failed: %s", name, e)
                items, status = [], "error"
            items_by_source[name] = items
            results[name] = {"items": len(items), "duration_s": round(time.time() - t0, 2), "status": status}
            self._last_run_times[name] = utcnow()
        self._stats = results
        logger.info("Connector run complete: %s", results)
        return items_by_source, results

    def run_all(self) -> dict[str, dict]:
        """Fetch from all enabled connectors and return per-source stats (no ingestion)."""
        return self.fetch_all()[1]

    def get_stats(self) -> dict:
        """Get connector statistics."""
        stats = {
            "enabled": self.config.enabled,
            "last_runs": self._last_run_times,
            "results": self._stats,
            "connectors": {
                "gmail": {
                    "connected": bool(self._gmail and self._gmail._mail),
                    "email": self.config.gmail_email,
                },
                "calendar": {
                    "connected": bool(self._calendar and self._calendar._connected),
                },
                "notes": {
                    "connected": bool(self._notes and self._notes._connected),
                },
            },
        }
        return stats

    def ingest_from_connectors(self) -> dict:
        """Fetch from all enabled connectors and queue every item for ingestion.

        Items are stored as text documents; re-runs are cheap because unchanged
        items dedupe by content hash.
        """
        from backend.services import jobs

        items_by_source, results = self.fetch_all()
        summary = {"queued": 0, "duplicates": 0, "errors": [], "job_ids": []}
        for source, items in items_by_source.items():
            for item in items:
                text = (item.get("full_text") or "").strip()
                if not text:
                    continue
                base = os.path.splitext(item.get("filename") or f"{source}_item")[0]
                try:
                    job = jobs.enqueue(text.encode("utf-8"), f"{base}.txt", item.get("title"), source=source)
                except ValueError as e:
                    summary["errors"].append(f"{source}: {e}")
                    continue
                if job["status"] == "duplicate":
                    summary["duplicates"] += 1
                else:
                    summary["queued"] += 1
                    summary["job_ids"].append(job["job_id"])
        return {**summary, "connector_results": results}
