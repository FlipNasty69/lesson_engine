from __future__ import annotations

import json
import os
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo


TIME_ZONE_NAME = "America/Monterrey"
MONTERREY = ZoneInfo(TIME_ZONE_NAME)
CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar"

_WEEKLY_WINDOWS = {
    0: ((time(9), time(12)), (time(13), time(16)), (time(20, 15), time(21))),
    1: ((time(9), time(12)),),
    2: ((time(9), time(12)), (time(13), time(16)), (time(20, 15), time(21))),
    3: ((time(9), time(12)), (time(13), time(16)), (time(20, 15), time(21))),
    4: ((time(9), time(12)), (time(13), time(16)), (time(20, 15), time(21))),
    5: ((time(19), time(21)),),
    6: ((time(15, 30), time(21)),),
}


class GoogleCalendarError(RuntimeError):
    pass


def calendar_configuration() -> tuple[str, str]:
    credentials_json = os.environ.get("GOOGLE_CREDENTIALS_JSON", "").strip()
    calendar_id = os.environ.get("GOOGLE_CALENDAR_ID", "").strip()
    if not credentials_json or not calendar_id:
        raise GoogleCalendarError(
            "Google Calendar is not configured yet. Set GOOGLE_CREDENTIALS_JSON "
            "and GOOGLE_CALENDAR_ID to enable call booking."
        )
    return credentials_json, calendar_id


def build_calendar_service():
    credentials_json, _ = calendar_configuration()
    try:
        from google.auth import load_credentials_from_dict
        from google.auth.exceptions import DefaultCredentialsError
        from googleapiclient.discovery import build
    except ImportError as error:
        raise GoogleCalendarError(
            "Google Calendar dependencies are missing. Install the project requirements."
        ) from error

    try:
        credential_data = json.loads(credentials_json)
    except json.JSONDecodeError as error:
        raise GoogleCalendarError(
            "GOOGLE_CREDENTIALS_JSON must contain a valid credentials JSON object."
        ) from error
    if not isinstance(credential_data, dict):
        raise GoogleCalendarError(
            "GOOGLE_CREDENTIALS_JSON must contain a credentials JSON object."
        )
    try:
        credentials, _ = load_credentials_from_dict(
            credential_data, scopes=[CALENDAR_SCOPE]
        )
    except (DefaultCredentialsError, ValueError, KeyError) as error:
        raise GoogleCalendarError(
            "GOOGLE_CREDENTIALS_JSON is missing valid Google Calendar credentials."
        ) from error
    return build("calendar", "v3", credentials=credentials, cache_discovery=False)


def _calendar_id() -> str:
    return calendar_configuration()[1]


def _parse_google_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _free_busy_intervals(service, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    calendar_id = _calendar_id()
    from googleapiclient.errors import HttpError

    try:
        result = service.freebusy().query(
            body={
                "timeMin": start.isoformat(),
                "timeMax": end.isoformat(),
                "timeZone": TIME_ZONE_NAME,
                "items": [{"id": calendar_id}],
            }
        ).execute()
    except HttpError as error:
        raise GoogleCalendarError(
            f"Google Calendar free/busy lookup failed (HTTP {error.resp.status})."
        ) from error
    calendars = result.get("calendars", {})
    calendar = calendars.get(calendar_id)
    if not isinstance(calendar, dict):
        raise GoogleCalendarError("Google Calendar did not return free/busy data.")
    return [
        (_parse_google_datetime(item["start"]), _parse_google_datetime(item["end"]))
        for item in calendar.get("busy", [])
    ]


def available_slots(
    include_later: bool = False,
    now: datetime | None = None,
    service=None,
) -> dict:
    calendar_configuration()
    if now is None:
        local_now = datetime.now(MONTERREY)
    elif now.tzinfo is None:
        local_now = now.replace(tzinfo=MONTERREY)
    else:
        local_now = now.astimezone(MONTERREY)
    first_date = local_now.date()
    last_date = first_date + timedelta(days=14)
    range_start = local_now
    range_end = datetime.combine(last_date + timedelta(days=1), time.min, MONTERREY)
    calendar_service = service or build_calendar_service()
    busy_intervals = _free_busy_intervals(calendar_service, range_start, range_end)
    earliest_start = local_now + timedelta(hours=2)

    nearby = []
    later = []
    for day_offset in range(15):
        current_date = first_date + timedelta(days=day_offset)
        for window_start, window_end in _WEEKLY_WINDOWS[current_date.weekday()]:
            window_begin = datetime.combine(current_date, window_start, MONTERREY)
            window_finish = datetime.combine(current_date, window_end, MONTERREY)
            slot_start = window_begin
            while slot_start + timedelta(minutes=15) <= window_finish:
                slot_end = slot_start + timedelta(minutes=15)
                is_busy = any(
                    slot_start < busy_end.astimezone(MONTERREY)
                    and slot_end > busy_start.astimezone(MONTERREY)
                    for busy_start, busy_end in busy_intervals
                )
                if slot_start >= earliest_start and not is_busy:
                    slot = {
                        "start": slot_start.isoformat(timespec="seconds"),
                        "date": slot_start.strftime("%A, %B %d"),
                        "time": slot_start.strftime("%I:%M %p").lstrip("0"),
                    }
                    (nearby if day_offset < 3 else later).append(slot)
                slot_start = slot_end

    automatically_extended = not nearby
    if include_later or automatically_extended:
        slots = nearby + later
    else:
        slots = nearby
    return {
        "slots": slots,
        "extended": bool(include_later or automatically_extended),
        "extended_due_to_no_nearby_slots": automatically_extended,
        "time_zone": TIME_ZONE_NAME,
    }


def create_call_event(
    start: datetime,
    student_name: str,
    phone: str,
    lessons: list[dict],
    service=None,
) -> str:
    _, calendar_id = calendar_configuration()
    calendar_service = service or build_calendar_service()
    end = start + timedelta(minutes=15)
    event = {
        "summary": f"15-minute lesson call | {student_name} | {phone}",
        "description": _event_description(student_name, phone, lessons),
        "start": {"dateTime": start.astimezone(MONTERREY).isoformat(), "timeZone": TIME_ZONE_NAME},
        "end": {"dateTime": end.astimezone(MONTERREY).isoformat(), "timeZone": TIME_ZONE_NAME},
        "reminders": {"useDefault": True},
    }
    from googleapiclient.errors import HttpError

    try:
        created = calendar_service.events().insert(
            calendarId=calendar_id, body=event, sendUpdates="all"
        ).execute()
    except HttpError as error:
        raise GoogleCalendarError(
            f"Google Calendar could not create the call event (HTTP {error.resp.status})."
        ) from error
    event_id = created.get("id")
    if not event_id:
        raise GoogleCalendarError("Google Calendar did not return a call event ID.")
    return event_id


def update_call_event(
    event_id: str,
    student_name: str,
    phone: str,
    lessons: list[dict],
    service=None,
) -> None:
    _, calendar_id = calendar_configuration()
    calendar_service = service or build_calendar_service()
    body = {
        "summary": f"15-minute lesson call | {student_name} | {phone}",
        "description": _event_description(student_name, phone, lessons),
    }
    from googleapiclient.errors import HttpError

    try:
        calendar_service.events().patch(
            calendarId=calendar_id, eventId=event_id, body=body, sendUpdates="all"
        ).execute()
    except HttpError as error:
        raise GoogleCalendarError(
            f"Google Calendar could not update the call event (HTTP {error.resp.status})."
        ) from error


def delete_call_event(event_id: str, service=None) -> None:
    _, calendar_id = calendar_configuration()
    calendar_service = service or build_calendar_service()
    from googleapiclient.errors import HttpError

    try:
        calendar_service.events().delete(
            calendarId=calendar_id, eventId=event_id, sendUpdates="all"
        ).execute()
    except HttpError as error:
        raise GoogleCalendarError(
            f"Google Calendar could not remove a duplicate call event (HTTP {error.resp.status})."
        ) from error


def _event_description(student_name: str, phone: str, lessons: list[dict]) -> str:
    lesson_lines = "\n".join(f"- {lesson['title']}" for lesson in lessons) or "- None"
    return (
        f"Student: {student_name}\n"
        f"Phone: {phone}\n\n"
        f"Completed lessons to review:\n{lesson_lines}"
    )

