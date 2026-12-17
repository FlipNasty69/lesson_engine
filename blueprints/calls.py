from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from flask import Blueprint, current_app, g, jsonify, request
from sqlalchemy import MetaData, Table, func, insert, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from database.init_db import _call_scheduler_tables
from integrations import google_calendar, supabase
from integrations.google_calendar import MONTERREY


calls_bp = Blueprint("calls", __name__)
_PHONE_CHARS = re.compile(r"^[+0-9().\-\s]{7,30}$")


class _BookingConflict(Exception):
    pass


def _engine():
    return current_app.extensions["lesson_engine"]


def _tables():
    _, state, bookings = _call_scheduler_tables()
    return state, bookings


def _completed_course_lessons(connection) -> list[dict]:
    from blueprints.dashboard import _tables as dashboard_tables

    catalog, progress = dashboard_tables()
    course_lessons = connection.execute(
        select(catalog.c.table_name, catalog.c.title)
        .where(catalog.c.lesson_type == "course")
        .order_by(catalog.c.order_index)
    ).mappings().all()
    remote_progress = None
    if getattr(g, "access_token", None):
        remote_progress = supabase.progress_for_user(g.access_token, g.user_id)

    completed = []
    for lesson in course_lessons:
        table = Table(
            lesson["table_name"], MetaData(), autoload_with=connection
        )
        row_count = connection.execute(
            select(func.count()).select_from(table)
        ).scalar_one()
        if remote_progress is None:
            completed_count = connection.execute(
                select(func.count())
                .select_from(progress)
                .where(
                    progress.c.user_id == g.user_id,
                    progress.c.lesson_table == lesson["table_name"],
                    progress.c.completed.is_(True),
                )
            ).scalar_one()
        else:
            completed_count = sum(
                bool(row.get("completed"))
                for row in remote_progress
                if row.get("lesson_table") == lesson["table_name"]
            )
        if row_count and completed_count >= row_count:
            completed.append(
                {"table_name": lesson["table_name"], "title": lesson["title"]}
            )
    return completed


def _save_state(connection, state, bookings, lessons: list[dict]) -> dict:
    booking = connection.execute(
        select(bookings).where(bookings.c.user_id == g.user_id)
    ).mappings().first()
    can_book = bool(lessons) and booking is None
    has_active_call = bool(
        booking
        and datetime.fromisoformat(booking["starts_at"]).astimezone(timezone.utc)
        > datetime.now(timezone.utc)
    )
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    values = {
        "can_book_call": can_book,
        "has_active_call": has_active_call,
        "completed_lessons_json": json.dumps(lessons),
        "updated_at": now,
    }
    existing = connection.execute(
        select(state).where(state.c.user_id == g.user_id)
    ).mappings().first()
    if existing:
        connection.execute(
            update(state).where(state.c.user_id == g.user_id).values(**values)
        )
    else:
        connection.execute(insert(state).values(user_id=g.user_id, **values))
    return {
        **values,
        "booked_at": booking["starts_at"] if booking else None,
    }


def refresh_call_state() -> dict:
    """Refresh completion bundles and synchronize a booked event if needed."""
    state, bookings = _tables()
    with _engine().begin() as connection:
        completed_lessons = _completed_course_lessons(connection)
        current_state = _save_state(connection, state, bookings, completed_lessons)
        booking = connection.execute(
            select(bookings).where(bookings.c.user_id == g.user_id)
        ).mappings().first()
        changed_bundle = bool(
            booking
            and booking["completed_lessons_json"] != json.dumps(completed_lessons)
        )
        if changed_bundle:
            event_details = dict(booking)
    if changed_bundle:
        google_calendar.update_call_event(
            event_details["event_id"],
            event_details["student_name"],
            event_details["phone"],
            completed_lessons,
        )
        with _engine().begin() as connection:
            connection.execute(
                update(bookings)
                .where(bookings.c.user_id == g.user_id)
                .values(completed_lessons_json=json.dumps(completed_lessons))
            )
    return current_state


@calls_bp.get("/api/calls/status")
def call_status():
    if getattr(g, "is_test_mode", False):
        return jsonify(can_book_call=False, has_active_call=False, booked_at=None)
    try:
        state = refresh_call_state()
    except supabase.SupabaseError:
        raise
    except google_calendar.GoogleCalendarError as error:
        current_app.logger.exception("Could not synchronize the student's call bundle")
        return jsonify(error=str(error)), 503
    return jsonify(
        can_book_call=state["can_book_call"],
        has_active_call=state["has_active_call"],
        booked_at=state["booked_at"],
        completed_lessons=json.loads(state["completed_lessons_json"]),
    )


@calls_bp.get("/api/calls/slots")
def call_slots():
    if getattr(g, "is_test_mode", False):
        return jsonify(error="Call booking is unavailable in test mode."), 403
    _, bookings = _tables()
    with _engine().connect() as connection:
        booking = connection.execute(
            select(bookings.c.id).where(bookings.c.user_id == g.user_id)
        ).first()
        completed_lessons = _completed_course_lessons(connection)
    if booking:
        return jsonify(error="A call has already been booked for this account."), 409
    if not completed_lessons:
        return jsonify(error="Complete a lesson before booking a call."), 403
    try:
        result = google_calendar.available_slots(
            include_later=request.args.get("later") == "1"
        )
    except google_calendar.GoogleCalendarError as error:
        return jsonify(error=str(error)), 503
    return jsonify(result)


@calls_bp.post("/api/calls/book")
def book_call():
    if getattr(g, "is_test_mode", False):
        return jsonify(error="Call booking is unavailable in test mode."), 403
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="A JSON object is required."), 400
    raw_start = payload.get("start")
    phone = payload.get("phone")
    if not isinstance(raw_start, str):
        return jsonify(error="Choose an available 15-minute time slot."), 400
    if not isinstance(phone, str) or not _PHONE_CHARS.fullmatch(phone.strip()):
        return jsonify(error="Enter a valid phone number."), 400
    if sum(character.isdigit() for character in phone) < 7:
        return jsonify(error="Enter a valid phone number."), 400
    try:
        parsed_start = datetime.fromisoformat(raw_start)
    except ValueError:
        return jsonify(error="The selected time slot is invalid."), 400
    if parsed_start.tzinfo is None:
        return jsonify(error="The selected time slot must include its timezone."), 400
    selected_start = parsed_start.astimezone(MONTERREY)

    state, bookings = _tables()
    with _engine().connect() as connection:
        existing_booking = connection.execute(
            select(bookings.c.id).where(bookings.c.user_id == g.user_id)
        ).first()
        if existing_booking:
            return jsonify(error="A call has already been booked for this account."), 409
        completed_lessons = _completed_course_lessons(connection)
    if not completed_lessons:
        return jsonify(error="Complete a lesson before booking a call."), 403

    try:
        available = google_calendar.available_slots(include_later=True)
    except google_calendar.GoogleCalendarError as error:
        return jsonify(error=str(error)), 503
    selected_slot = next(
        (
            slot
            for slot in available["slots"]
            if datetime.fromisoformat(slot["start"]).astimezone(timezone.utc)
            == selected_start.astimezone(timezone.utc)
        ),
        None,
    )
    if not selected_slot:
        return jsonify(error="That time is no longer available. Please choose another."), 409

    student_name = (
        getattr(g, "student_name", "")
        or getattr(g, "student_email", "").partition("@")[0]
        or "Student"
    )
    try:
        event_id = google_calendar.create_call_event(
            selected_start, student_name, phone.strip(), completed_lessons
        )
    except google_calendar.GoogleCalendarError as error:
        return jsonify(error=str(error)), 503

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    starts_at = selected_start.isoformat(timespec="seconds")
    try:
        with _engine().begin() as connection:
            already_booked = connection.execute(
                select(bookings.c.id).where(bookings.c.user_id == g.user_id)
            ).first()
            if already_booked:
                raise _BookingConflict
            connection.execute(
                insert(bookings).values(
                    user_id=g.user_id,
                    event_id=event_id,
                    starts_at=starts_at,
                    phone=phone.strip(),
                    student_name=student_name,
                    completed_lessons_json=json.dumps(completed_lessons),
                    created_at=now,
                )
            )
            _save_state(connection, state, bookings, completed_lessons)
    except (IntegrityError, _BookingConflict):
        try:
            google_calendar.delete_call_event(event_id)
        except google_calendar.GoogleCalendarError:
            current_app.logger.exception(
                "Could not remove a duplicate calendar event after a booking conflict"
            )
        return jsonify(error="A call was booked concurrently. Refresh the page."), 409
    except SQLAlchemyError:
        try:
            google_calendar.delete_call_event(event_id)
        except google_calendar.GoogleCalendarError:
            current_app.logger.exception(
                "Could not remove a calendar event after the booking was not saved"
            )
        current_app.logger.exception("Could not save a new student call booking")
        return jsonify(error="The call could not be saved. Please choose another time."), 503
    return jsonify(
        booked=True,
        can_book_call=False,
        has_active_call=True,
        starts_at=starts_at,
        message="Your 15-minute call is booked.",
    ), 201
