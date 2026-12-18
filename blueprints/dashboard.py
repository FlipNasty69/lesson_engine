from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone

from flask import Blueprint, current_app, g, jsonify, render_template, request, url_for
from sqlalchemy import MetaData, Table, func, insert, select, update

from database.init_db import _metadata
from database.world import world_nodes
from integrations import supabase


dashboard_bp = Blueprint("dashboard", __name__)


def _engine():
    return current_app.extensions["lesson_engine"]


def _tables():
    _, catalog, _, progress = _metadata()
    return catalog, progress


def _lesson_is_available(connection, catalog, progress, lesson, user_id: str) -> bool:
    if getattr(g, "is_test_mode", False):
        return True
    if lesson["lesson_type"] == "course":
        previous = connection.execute(
            select(catalog.c.table_name)
            .where(
                catalog.c.lesson_type == "course",
                catalog.c.show_on_progression.is_(True),
                catalog.c.order_index < lesson["order_index"],
            )
            .order_by(catalog.c.order_index)
        ).scalars().all()
    else:
        return True

    for table_name in previous:
        lesson_table = Table(table_name, MetaData(), autoload_with=connection)
        row_count = connection.execute(
            select(func.count()).select_from(lesson_table)
        ).scalar_one()
        if getattr(g, "access_token", None):
            records = supabase.progress_for_lesson(
                g.access_token, user_id, table_name
            )
            completed_count = sum(bool(record["completed"]) for record in records)
        else:
            completed_count = connection.execute(
                select(func.count())
                .select_from(progress)
                .where(
                    progress.c.user_id == user_id,
                    progress.c.lesson_table == table_name,
                    progress.c.completed.is_(True),
                )
            ).scalar_one()
        if row_count == 0 or completed_count < row_count:
            return False
    return True


def _completion_streak(completed_dates: list[date]) -> int:
    unique_dates = set(completed_dates)
    today = date.today()
    current = today if today in unique_dates else today - timedelta(days=1)
    if current not in unique_dates:
        return 0
    streak = 0
    while current in unique_dates:
        streak += 1
        current -= timedelta(days=1)
    return streak


@dashboard_bp.get("/")
def index():
    catalog, progress = _tables()
    user_id = g.user_id
    with _engine().connect() as connection:
        if getattr(g, "is_test_mode", False):
            total_xp = 0
            completed_at_values = []
        elif getattr(g, "access_token", None):
            records = supabase.progress_for_user(g.access_token, user_id)
            total_xp = sum(int(record.get("xp") or 0) for record in records)
            completed_at_values = [
                datetime.fromisoformat(record["completed_at"].replace("Z", "+00:00"))
                for record in records
                if record.get("completed") and record.get("completed_at")
            ]
        else:
            total_xp = connection.execute(
                select(func.coalesce(func.sum(progress.c.xp), 0)).where(
                    progress.c.user_id == user_id
                )
            ).scalar_one()
            completed_at_values = connection.execute(
                select(progress.c.completed_at).where(
                    progress.c.user_id == user_id,
                    progress.c.completed.is_(True),
                    progress.c.completed_at.is_not(None),
                )
            ).scalars().all()
        independent_lessons = connection.execute(
            select(
                world_nodes.c.id,
                world_nodes.c.name,
                world_nodes.c.description,
                world_nodes.c.order_index,
            )
            .where(
                world_nodes.c.type == "lesson",
                world_nodes.c.destination_type == "internal",
            )
            .order_by(world_nodes.c.order_index, world_nodes.c.name)
        ).mappings().all()
        course_lessons = connection.execute(
            select(
                catalog.c.table_name,
                catalog.c.title,
                catalog.c.description,
                catalog.c.lesson_type,
                catalog.c.order_index,
            )
            .where(
                catalog.c.lesson_type == "course",
                catalog.c.show_on_progression.is_(True),
            )
            .order_by(catalog.c.order_index, catalog.c.title)
        ).mappings().all()
        progression_lessons = []
        for number, lesson in enumerate(course_lessons, start=1):
            available = _lesson_is_available(
                connection, catalog, progress, lesson, user_id
            )
            progression_lessons.append(
                {
                    "number": number,
                    "title": lesson["title"],
                    "description": lesson["description"],
                    "registered": True,
                    "url": (
                        url_for(
                            "lesson.lesson_player",
                            lesson_table_name=lesson["table_name"],
                        )
                        if available
                        else None
                    ),
                }
            )
        while len(progression_lessons) < 5:
            number = len(progression_lessons) + 1
            progression_lessons.append(
                {
                    "number": number,
                    "title": f"Lesson {number}",
                    "description": "",
                    "registered": False,
                    "url": None,
                }
            )
    dates = [
        value.date() if isinstance(value, datetime) else value
        for value in completed_at_values
    ]
    return render_template(
        "dashboard.html",
        progression_lessons=progression_lessons,
        independent_lessons=independent_lessons,
        xp=int(total_xp or 0),
        streak=_completion_streak(dates),
    )


@dashboard_bp.route("/api/progress", methods=["GET", "POST"])
def progress_api():
    catalog, progress = _tables()
    user_id = g.user_id
    if request.method == "GET":
        if getattr(g, "is_test_mode", False):
            empty = _empty_progress()
            if request.args.get("lesson_table") is not None:
                return jsonify(progress=empty)
            return jsonify(progress=[], xp=0, tracked=False)
        if getattr(g, "access_token", None):
            rows = supabase.progress_for_user(g.access_token, user_id)
            lesson_table = request.args.get("lesson_table")
            row_id_arg = request.args.get("row_id")
            if lesson_table is not None and row_id_arg is not None:
                try:
                    row_id = int(row_id_arg)
                except ValueError:
                    return jsonify(error="row_id must be an integer"), 400
                record = next(
                    (
                        row
                        for row in rows
                        if row["lesson_table"] == lesson_table
                        and int(row["row_id"]) == row_id
                    ),
                    None,
                )
                return jsonify(progress=_progress_dict(record))
            return jsonify(
                progress=rows,
                xp=sum(int(row.get("xp") or 0) for row in rows),
                tracked=True,
            )
        lesson_table = request.args.get("lesson_table")
        row_id_arg = request.args.get("row_id")
        with _engine().connect() as connection:
            if lesson_table is not None and row_id_arg is not None:
                try:
                    row_id = int(row_id_arg)
                except ValueError:
                    return jsonify(error="row_id must be an integer"), 400
                result = connection.execute(
                    select(progress).where(
                        progress.c.user_id == user_id,
                        progress.c.lesson_table == lesson_table,
                        progress.c.row_id == row_id,
                    )
                ).mappings().first()
                return jsonify(progress=_progress_dict(result))
            rows = connection.execute(
                select(progress).where(progress.c.user_id == user_id)
            ).mappings().all()
            total_xp = connection.execute(
                select(func.coalesce(func.sum(progress.c.xp), 0)).where(
                    progress.c.user_id == user_id
                )
            ).scalar_one()
        return jsonify(
            progress=[_progress_dict(row) for row in rows],
            xp=int(total_xp or 0),
        )

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="A JSON object is required"), 400
    lesson_table = payload.get("lesson_table")
    row_id = payload.get("row_id")
    try:
        row_id = int(row_id)
    except (TypeError, ValueError):
        return jsonify(error="row_id must be an integer"), 400
    if not isinstance(lesson_table, str):
        return jsonify(error="lesson_table must be a string"), 400
    completed = payload.get("completed", False)
    activity_completed = payload.get("activity_completed", False)
    if not isinstance(completed, bool) or not isinstance(activity_completed, bool):
        return jsonify(error="completed and activity_completed must be booleans"), 400
    try:
        score = float(payload.get("score", 0))
    except (TypeError, ValueError):
        return jsonify(error="score must be numeric"), 400
    if not math.isfinite(score) or score < 0:
        return jsonify(error="score cannot be negative"), 400

    with _engine().begin() as connection:
        registered = connection.execute(
            select(catalog).where(catalog.c.table_name == lesson_table)
        ).mappings().first()
        if not registered:
            return jsonify(error="Unknown lesson table"), 404
        if not _lesson_is_available(
            connection, catalog, progress, registered, user_id
        ):
            return jsonify(error="This lesson is locked"), 404
        lesson = Table(lesson_table, MetaData(), autoload_with=connection)
        if "id" not in lesson.c or not connection.execute(
            select(lesson.c.id).where(lesson.c.id == row_id)
        ).first():
            return jsonify(error="Unknown lesson row"), 404

        if getattr(g, "is_test_mode", False):
            return jsonify(
                progress=_empty_progress(),
                xp_awarded=0,
                tracked=False,
            ), 200
        response_progress = None
        xp_delta = 0
        tracked = True
        if getattr(g, "access_token", None):
            saved = supabase.record_progress(
                g.access_token,
                {
                    "p_lesson_table": lesson_table,
                    "p_row_id": row_id,
                    "p_completed": completed,
                    "p_activity_completed": activity_completed,
                    "p_score": score,
                },
            )
            if isinstance(saved, list):
                saved = saved[0] if saved else None
            if not isinstance(saved, dict):
                raise supabase.SupabaseError("Supabase did not return saved progress.")
            response_progress = _progress_dict(saved)
            xp_delta = int(saved.get("xp_awarded") or 0)
        else:
            existing = connection.execute(
                select(progress).where(
                    progress.c.user_id == user_id,
                    progress.c.lesson_table == lesson_table,
                    progress.c.row_id == row_id,
                )
            ).mappings().first()
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            newly_completed = completed and not (existing and existing["completed"])
            xp_delta = 10 if newly_completed else 0
            values = {
                "score": max(float(existing["score"]) if existing else 0, score),
                "xp": (int(existing["xp"]) if existing else 0) + xp_delta,
                "completed": completed or bool(existing and existing["completed"]),
                "activity_completed": activity_completed
                or bool(existing and existing["activity_completed"]),
                "completed_at": (
                    (existing["completed_at"] if existing and existing["completed"] else now)
                    if completed or (existing and existing["completed"])
                    else None
                ),
                "updated_at": now,
            }
            if existing:
                connection.execute(
                    update(progress)
                    .where(progress.c.id == existing["id"])
                    .values(**values)
                )
            else:
                connection.execute(
                    insert(progress).values(
                        user_id=user_id,
                        lesson_table=lesson_table,
                        row_id=row_id,
                        **values,
                    )
                )
            result = connection.execute(
                select(progress).where(
                    progress.c.user_id == user_id,
                    progress.c.lesson_table == lesson_table,
                    progress.c.row_id == row_id,
                )
            ).mappings().one()
            response_progress = _progress_dict(result)

    if completed:
        from blueprints.calls import refresh_call_state
        from integrations.google_calendar import GoogleCalendarError

        try:
            refresh_call_state()
        except GoogleCalendarError as error:
            current_app.logger.exception("Could not update the booked call lesson bundle")
            return jsonify(
                error="Progress was saved, but the booked call details could not be updated: "
                + str(error)
            ), 503

    return jsonify(
        progress=response_progress,
        xp_awarded=xp_delta,
        tracked=tracked,
    ), 200


def _empty_progress():
    return {
        "completed": False,
        "activity_completed": False,
        "score": 0,
        "xp": 0,
    }


def _progress_dict(row):
    if row is None:
        return _empty_progress()
    return {
        "lesson_table": row["lesson_table"],
        "row_id": row["row_id"],
        "completed": bool(row["completed"]),
        "activity_completed": bool(row["activity_completed"]),
        "score": float(row["score"]),
        "xp": int(row["xp"]),
    }
