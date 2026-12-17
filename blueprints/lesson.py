from __future__ import annotations

import json
import re

from flask import Blueprint, abort, current_app, g, jsonify, render_template, url_for
from sqlalchemy import MetaData, Table, select

from blueprints.dashboard import _lesson_is_available, _tables


lesson_bp = Blueprint("lesson", __name__)
_SAFE_TABLE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,79}$")
_AUDIO_SOURCE_SEPARATOR = re.compile(
    r"[\r\n;|]+|,\s*|\s+(?=(?:https?://|/static/))", re.IGNORECASE
)
_VALID_ZONES = {"header", "media_stage", "body", "footer_action"}
_VALID_ROLES = {
    "text_primary",
    "text_secondary",
    "image",
    "audio",
    "video",
    "app_link",
    "timing_rule",
    "interaction",
    "ignore",
}


def _engine():
    return current_app.extensions["lesson_engine"]


def _audio_sources(value: str | None) -> list[str]:
    if not value:
        return []
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, list) and all(
            isinstance(source, str) for source in parsed
        ):
            return [source.strip() for source in parsed if source.strip()]
    return [
        source.strip().strip("\"'")
        for source in _AUDIO_SOURCE_SEPARATOR.split(value)
        if source.strip().strip("\"'")
    ]


@lesson_bp.get("/lessons/<lesson_table_name>")
def lesson_player(lesson_table_name: str):
    catalog, _ = _tables()
    if not _SAFE_TABLE_NAME.fullmatch(lesson_table_name):
        abort(404)
    with _engine().connect() as connection:
        lesson = connection.execute(
            select(
                catalog.c.table_name,
                catalog.c.title,
                catalog.c.lesson_type,
                catalog.c.map_order,
                catalog.c.order_index,
            ).where(
                catalog.c.table_name == lesson_table_name
            )
        ).mappings().first()
    if not lesson:
        abort(404)
    with _engine().connect() as connection:
        if not _lesson_is_available(
            connection, catalog, _tables()[1], lesson, g.user_id
        ):
            abort(404)
    return render_template(
        "lesson_player.html",
        lesson_table=lesson["table_name"],
        lesson_title=lesson["title"],
        dashboard_url=url_for("dashboard.index"),
        lesson_api_template=url_for(
            "lesson.lesson_data", lesson_table_name="__LESSON_TABLE__"
        ),
        progress_api_url=url_for("dashboard.progress_api"),
        call_status_url=url_for("calls.call_status"),
        call_slots_url=url_for("calls.call_slots"),
        call_book_url=url_for("calls.book_call"),
    )


@lesson_bp.get("/api/lesson/<lesson_table_name>")
def lesson_data(lesson_table_name: str):
    catalog, _ = _tables()
    if not _SAFE_TABLE_NAME.fullmatch(lesson_table_name):
        return jsonify(error="Unknown lesson"), 404
    with _engine().connect() as connection:
        registered = connection.execute(
            select(
                catalog.c.table_name,
                catalog.c.lesson_type,
                catalog.c.map_order,
                catalog.c.order_index,
            ).where(
                catalog.c.table_name == lesson_table_name
            )
        ).mappings().first()
        if not registered:
            return jsonify(error="Unknown lesson"), 404
        progress = _tables()[1]
        if not _lesson_is_available(
            connection, catalog, progress, registered, g.user_id
        ):
            return jsonify(error="This grammar city is locked"), 404

        table = Table(lesson_table_name, MetaData(), autoload_with=connection)
        specs_table = Table("column_specifications", MetaData(), autoload_with=connection)
        specifications = connection.execute(select(specs_table)).mappings().all()
        specs_by_name = {row["column_name"]: row for row in specifications}
        rows = connection.execute(select(table).order_by(table.c.id)).mappings().all()

    normalized_rows = []
    for row in rows:
        blocks = []
        timing_instructions = {}
        for column_name in table.columns.keys():
            specification = specs_by_name.get(column_name)
            if not specification or specification["data_role"] == "ignore":
                continue
            role = specification["data_role"]
            zone = specification["render_zone"]
            if role == "app_link":
                continue
            if role not in _VALID_ROLES or zone not in _VALID_ZONES:
                current_app.logger.warning(
                    "Skipping invalid schema specification for column %s", column_name
                )
                continue
            raw_value = row[column_name]
            try:
                behavior_specs = json.loads(specification["specs_json"] or "{}")
            except json.JSONDecodeError:
                current_app.logger.exception(
                    "Invalid specs_json for column specification %s", column_name
                )
                return jsonify(error=f"Invalid specification for column {column_name}"), 500
            if not isinstance(behavior_specs, dict):
                return jsonify(error=f"Invalid specification for column {column_name}"), 500
            if role == "timing_rule":
                if raw_value:
                    try:
                        parsed = json.loads(raw_value) if isinstance(raw_value, str) else raw_value
                    except json.JSONDecodeError:
                        current_app.logger.exception("Invalid timing JSON in %s", column_name)
                        return jsonify(error=f"Invalid timing instructions in row {row['id']}"), 500
                    if not isinstance(parsed, dict):
                        return jsonify(
                            error=f"Timing instructions in row {row['id']} must be an object"
                        ), 500
                    timing_instructions.update(parsed)
            values = _audio_sources(raw_value) if role == "audio" else [raw_value]
            for value in values:
                if value is not None and not isinstance(value, (str, int, float, bool)):
                    value = str(value)
                blocks.append(
                    {
                        "column": column_name,
                        "role": role,
                        "zone": zone,
                        "value": value,
                        "specs": behavior_specs,
                    }
                )
        normalized_rows.append(
            {
                "row_id": row["id"],
                "blocks": blocks,
                "timing_instructions": timing_instructions,
            }
        )
    return jsonify(lesson_table=lesson_table_name, rows=normalized_rows)
