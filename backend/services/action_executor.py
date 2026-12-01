"""Agentic action executor for MEMORA (macOS Calendar, Reminders, Mail, Notes).

Every user-supplied value is passed to osascript as an argument and read via
`on run argv`. Values are never interpolated into AppleScript source, so text like
`" & (do shell script "...") & "` stays inert data.
"""
import logging
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)

OSASCRIPT_TIMEOUT_S = 30


@dataclass
class ActionContext:
    """Context for action execution."""
    action_type: str
    target: str
    parameters: dict = field(default_factory=dict)
    scheduled_at: Optional[datetime] = None
    priority: str = "medium"  # low, medium, high


# Static scripts: argv only, no string formatting.
_CALENDAR_SCRIPT = """
on run argv
    set {calName, theTitle, theDescription, startText, endText, theLocation} to items 1 thru 6 of argv
    tell application "Calendar"
        tell calendar calName
            set theEvent to make new event with properties {summary:theTitle, description:theDescription, start date:(date startText), end date:(date endText), location:theLocation}
            if (count of argv) > 6 then
                repeat with i from 7 to count of argv
                    tell theEvent to make new attendee at end of attendees with properties {email:(item i of argv)}
                end repeat
            end if
            return "Event created: " & summary of theEvent
        end tell
    end tell
end run
"""

_REMINDER_SCRIPT = """
on run argv
    set {listName, theTitle, theNotes} to items 1 thru 3 of argv
    tell application "Reminders"
        tell list listName
            make new reminder with properties {name:theTitle, body:theNotes}
        end tell
    end tell
end run
"""

_EMAIL_SCRIPT = """
on run argv
    set {theSubject, theBody, theRecipient} to items 1 thru 3 of argv
    tell application "Mail"
        set newMessage to make new outgoing message with properties {subject:theSubject, content:theBody, visible:true}
        tell newMessage
            make new to recipient at end of to recipients with properties {name:theRecipient, address:theRecipient}
        end tell
    end tell
end run
"""

_NOTE_SCRIPT = """
on run argv
    set {folderName, theTitle, theBody} to items 1 thru 3 of argv
    tell application "Notes"
        tell account "iCloud"
            make new note at folder folderName with properties {name:theTitle, body:theBody}
        end tell
    end tell
end run
"""


def _arg(value) -> str:
    """Coerce a parameter to a plain string argv item."""
    return "" if value is None else str(value).replace("\x00", "")


def run_osascript(script: str, args: list) -> subprocess.CompletedProcess:
    """Run a static AppleScript with user values as argv (never as source)."""
    return subprocess.run(
        ["osascript", "-e", script, *[_arg(a) for a in args]],
        capture_output=True,
        text=True,
        timeout=OSASCRIPT_TIMEOUT_S,
    )


def _result(proc: subprocess.CompletedProcess, ok_message: str) -> dict:
    if proc.returncode == 0:
        return {"success": True, "message": proc.stdout.strip() or ok_message}
    return {"success": False, "error": proc.stderr.strip()}


class ActionExecutor:
    """Execute proposed actions."""

    @staticmethod
    def execute_calendar_event(context: ActionContext) -> dict:
        """Create a calendar event using macOS Calendar."""
        p = context.parameters
        attendees = p.get("attendees") or []
        if isinstance(attendees, str):
            attendees = [attendees]
        try:
            proc = run_osascript(_CALENDAR_SCRIPT, [
                p.get("calendar", "Personal"),
                context.target,
                p.get("description", ""),
                p.get("start_date", ""),
                p.get("end_date", ""),
                p.get("location", ""),
                *attendees,
            ])
            return _result(proc, "Event created")
        except Exception as e:
            logger.exception("Calendar action failed")
            return {"success": False, "error": str(e)}

    @staticmethod
    def execute_reminder(context: ActionContext) -> dict:
        """Create a reminder using macOS Reminders."""
        p = context.parameters
        try:
            proc = run_osascript(_REMINDER_SCRIPT, [
                p.get("list", "Reminders"),
                context.target,
                p.get("notes", ""),
            ])
            return _result(proc, "Reminder created")
        except Exception as e:
            logger.exception("Reminder action failed")
            return {"success": False, "error": str(e)}

    @staticmethod
    def execute_email_draft(context: ActionContext) -> dict:
        """Draft an email in macOS Mail (opens a draft; never sends)."""
        p = context.parameters
        try:
            proc = run_osascript(_EMAIL_SCRIPT, [
                context.target,
                p.get("body", ""),
                p.get("recipient", ""),
            ])
            return _result(proc, "Email draft created")
        except Exception as e:
            logger.exception("Email draft action failed")
            return {"success": False, "error": str(e)}

    @staticmethod
    def execute_note(context: ActionContext) -> dict:
        """Create a note in Apple Notes."""
        p = context.parameters
        try:
            proc = run_osascript(_NOTE_SCRIPT, [
                p.get("notebook", "Notes"),
                context.target,
                p.get("content", ""),
            ])
            return _result(proc, "Note created")
        except Exception as e:
            logger.exception("Note action failed")
            return {"success": False, "error": str(e)}

    @staticmethod
    def execute(context: ActionContext) -> dict:
        """Execute an action based on its type."""
        executors = {
            "calendar_event": ActionExecutor.execute_calendar_event,
            "reminder": ActionExecutor.execute_reminder,
            "email_draft": ActionExecutor.execute_email_draft,
            "note": ActionExecutor.execute_note,
        }
        executor = executors.get(context.action_type)
        if not executor:
            return {"success": False, "error": f"Unknown action type: {context.action_type}"}
        return executor(context)

    @staticmethod
    def get_available_actions() -> list[dict]:
        """Get list of available action types."""
        return [
            {
                "type": "calendar_event",
                "name": "Create Calendar Event",
                "description": "Create a new event in macOS Calendar",
                "parameters": ["title", "start_date", "end_date", "location", "attendees"],
            },
            {
                "type": "reminder",
                "name": "Create Reminder",
                "description": "Create a reminder in macOS Reminders",
                "parameters": ["title", "due_date", "notes"],
            },
            {
                "type": "email_draft",
                "name": "Draft Email",
                "description": "Create a draft email in macOS Mail",
                "parameters": ["recipient", "subject", "body"],
            },
            {
                "type": "note",
                "name": "Create Note",
                "description": "Create a note in Apple Notes",
                "parameters": ["title", "content", "notebook"],
            },
        ]
