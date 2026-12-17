from __future__ import annotations

import hmac
import json
import re
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

from flask import (
    Blueprint,
    abort,
    current_app,
    jsonify,
    make_response,
    render_template,
    redirect,
    request,
    session,
    url_for,
)
from sqlalchemy import MetaData, Table, delete, insert, select, update

from database.world import (
    WORLD_ROOT_ID,
    WORLD_STATUSES,
    world_applications,
    world_nodes,
    world_revisions,
)


world_bp = Blueprint("world", __name__)
_NODE_TYPES = {"world", "city", "district", "building", "department", "lesson"}
_ALLOWED_PARENTS = {
    "world": {None},
    "city": {"world"},
    "district": {"city"},
    "building": {"city", "district"},
    "department": {"building"},
    "lesson": {"building", "department"},
}
_APPLICATION_FIELDS = {
    "name",
    "application_type",
    "destination",
    "integration_method",
    "display_label",
    "active",
    "order_index",
}
_NODE_FIELDS = {
    "name",
    "description",
    "parent_id",
    "order_index",
    "map_x",
    "map_y",
    "icon",
    "visual_style",
    "color",
    "status",
    "destination_type",
    "destination_url",
}
_MAX_WORLD_REVISIONS = 50


def _engine():
    return current_app.extensions["lesson_engine"]


def _utcnow():
    return datetime.now(timezone.utc)


def _editor_login_is_configured() -> bool:
    return bool(
        current_app.config.get("WORLD_EDITOR_ADMIN_EMAIL")
        and current_app.config.get("WORLD_EDITOR_PASSWORD")
    )


def _editor_is_authorized() -> bool:
    admin_email = current_app.config.get("WORLD_EDITOR_ADMIN_EMAIL", "")
    return bool(
        _editor_login_is_configured()
        and session.get("world_editor_authenticated")
        and session.get("world_editor_admin_email") == admin_email
    )


@world_bp.before_request
def _protect_world_editor():
    is_editor_route = request.path == "/world/editor" or request.path.startswith(
        "/api/world/"
    )
    if not is_editor_route:
        return None
    if not _editor_is_authorized():
        if (
            _editor_login_is_configured()
            and request.method == "GET"
            and request.path == "/world/editor"
        ):
            return redirect(url_for("world.editor_login"))
        return jsonify(
            error="Administrator sign-in is required to access the structural editor."
        ), 403
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        expected = session.get("world_editor_csrf")
        supplied = request.headers.get("X-CSRF-Token", "")
        if not expected or not hmac.compare_digest(
            expected.encode("utf-8"), supplied.encode("utf-8")
        ):
            return jsonify(error="Invalid editor request token."), 403
    return None


def _rows(connection):
    return connection.execute(
        select(world_nodes).order_by(world_nodes.c.order_index, world_nodes.c.name)
    ).mappings().all()


def _application_rows(connection):
    return connection.execute(
        select(world_applications).order_by(
            world_applications.c.order_index, world_applications.c.name
        )
    ).mappings().all()


def _jsonable(row):
    result = dict(row)
    for key, value in result.items():
        if isinstance(value, datetime):
            result[key] = value.isoformat()
    return result


def _build_tree(connection):
    nodes = [_jsonable(row) for row in _rows(connection)]
    applications = [_jsonable(row) for row in _application_rows(connection)]
    by_id = {node["id"]: {**node, "children": [], "applications": []} for node in nodes}
    for application in applications:
        lesson = by_id.get(application["lesson_id"])
        if lesson:
            lesson["applications"].append(application)
    roots = []
    for node in by_id.values():
        parent_id = node["parent_id"]
        if parent_id is None:
            roots.append(node)
        elif parent_id in by_id:
            by_id[parent_id]["children"].append(node)
    if len(roots) != 1 or roots[0]["id"] != WORLD_ROOT_ID:
        current_app.logger.error("World hierarchy has no unique configured root")
        abort(500, description="The world hierarchy is invalid.")
    return roots[0]


def _find_path(connection, node):
    rows = {row["id"]: dict(row) for row in _rows(connection)}
    path = []
    current = rows.get(node["id"])
    while current:
        path.append(current)
        current = rows.get(current["parent_id"])
    return list(reversed(path))


def _render_location(node_id):
    with _engine().connect() as connection:
        tree = _build_tree(connection)
        nodes = {node["id"]: node for node in _flatten_tree(tree)}
        node = nodes.get(node_id)
        if not node:
            abort(404)
        breadcrumb = _find_path(connection, node)
    if node["type"] == "lesson":
        if node["destination_type"] == "internal":
            destination = node["destination_url"] or ""
            match = re.fullmatch(r"/lessons/([A-Za-z_][A-Za-z0-9_]{0,79})", destination)
            if not match:
                current_app.logger.error(
                    "Invalid internal lesson destination for world node %s", node_id
                )
                abort(500, description="The configured lesson destination is invalid.")
            lesson_table = match.group(1)
            catalog = Table("lessons_catalog", MetaData(), autoload_with=_engine())
            with _engine().connect() as connection:
                registered = connection.execute(
                    select(catalog.c.table_name).where(
                        catalog.c.table_name == lesson_table
                    )
                ).first()
            if not registered:
                current_app.logger.error(
                    "World lesson node %s points to unregistered lesson %s",
                    node_id,
                    lesson_table,
                )
                abort(404)
            return redirect(
                url_for("lesson.lesson_player", lesson_table_name=lesson_table)
            )
        return render_template(
            "world_placeholder.html",
            node=node,
            breadcrumb=breadcrumb,
            world_url=url_for("world.index"),
        )
    return render_template(
        "world.html",
        node=node,
        children=node["children"],
        breadcrumb=breadcrumb,
        world_url=url_for("world.index"),
        editor_authorized=_editor_is_authorized(),
    )


def _flatten_tree(root):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node["children"]))


@world_bp.get("/world/")
def index():
    return _render_location(WORLD_ROOT_ID)


@world_bp.get("/world/<path:node_id>")
def location(node_id: str):
    return _render_location(node_id)


@world_bp.get("/world/editor/login")
def editor_login():
    if _editor_is_authorized():
        return redirect(url_for("world.editor"))
    if not _editor_login_is_configured():
        return render_template(
            "world_editor_login.html",
            error="Admin editor login is not configured.",
        ), 503
    return render_template("world_editor_login.html", error=None)


@world_bp.post("/world/editor/login")
def editor_login_submit():
    configured_email = current_app.config.get("WORLD_EDITOR_ADMIN_EMAIL", "")
    configured_password = current_app.config.get("WORLD_EDITOR_PASSWORD", "")
    supplied_email = request.form.get("email", "").strip().lower()
    supplied = request.form.get("password", "")
    valid_email = hmac.compare_digest(
        supplied_email.encode("utf-8"), configured_email.encode("utf-8")
    )
    valid_password = hmac.compare_digest(
        supplied.encode("utf-8"), configured_password.encode("utf-8")
    )
    if not _editor_login_is_configured() or not (valid_email and valid_password):
        return render_template(
            "world_editor_login.html", error="Email or password did not match."
        ), 401
    session.pop("world_editor_authenticated", None)
    session.pop("world_editor_admin_email", None)
    session.pop("world_editor_csrf", None)
    session["world_editor_authenticated"] = True
    session["world_editor_admin_email"] = configured_email
    session["world_editor_csrf"] = uuid.uuid4().hex
    return redirect(url_for("world.editor"))


@world_bp.get("/world/editor")
def editor():
    csrf_token = session.setdefault("world_editor_csrf", uuid.uuid4().hex)
    return render_template(
        "world_editor.html",
        csrf_token=csrf_token,
        editor_url=url_for("world.editor"),
        world_url=url_for("world.index"),
        tree_api_url=url_for("world.world_tree"),
        export_url=url_for("world.export_world"),
        import_url=url_for("world.import_world"),
        undo_url=url_for("world.undo_world"),
        is_remote=True,
    )


@world_bp.get("/world/editor/logout")
def editor_logout():
    for key in (
        "world_editor_authenticated",
        "world_editor_admin_email",
        "world_editor_csrf",
    ):
        session.pop(key, None)
    return redirect(url_for("world.index"))


@world_bp.get("/api/world/tree")
def world_tree():
    with _engine().connect() as connection:
        return jsonify(tree=_build_tree(connection))


def _snapshot(connection):
    payload = {
        "nodes": [_jsonable(row) for row in _rows(connection)],
        "applications": [_jsonable(row) for row in _application_rows(connection)],
    }
    connection.execute(
        insert(world_revisions).values(
            snapshot_json=json.dumps(payload, ensure_ascii=False),
            created_at=_utcnow(),
        )
    )
    expired_ids = connection.execute(
        select(world_revisions.c.id)
        .order_by(world_revisions.c.id.desc())
        .offset(_MAX_WORLD_REVISIONS)
    ).scalars().all()
    if expired_ids:
        connection.execute(
            delete(world_revisions).where(world_revisions.c.id.in_(expired_ids))
        )


def _normalize_order(connection, parent_id, ordered_ids):
    for index, node_id in enumerate(ordered_ids):
        connection.execute(
            update(world_nodes)
            .where(world_nodes.c.id == node_id, world_nodes.c.parent_id == parent_id)
            .values(order_index=index, updated_at=_utcnow())
        )


def _siblings(connection, parent_id, exclude_id=None):
    query = select(world_nodes.c.id).where(world_nodes.c.parent_id == parent_id)
    if exclude_id:
        query = query.where(world_nodes.c.id != exclude_id)
    return list(connection.execute(query.order_by(world_nodes.c.order_index)).scalars())


def _valid_parent(connection, node_type, parent_id):
    if not isinstance(node_type, str) or node_type not in _NODE_TYPES:
        return False
    if parent_id is None:
        return None in _ALLOWED_PARENTS[node_type]
    if not isinstance(parent_id, str):
        return False
    parent_type = connection.execute(
        select(world_nodes.c.type).where(world_nodes.c.id == parent_id)
    ).scalar_one_or_none()
    return parent_type in _ALLOWED_PARENTS[node_type]


def _safe_destination(value):
    if not value:
        return True
    value = str(value).strip()
    parsed = urlparse(value)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return True
    return value.startswith("/") and not value.startswith("//") and not parsed.scheme


def _safe_color(value):
    return not value or bool(
        re.fullmatch(
            r"(#[0-9a-fA-F]{3,8}|[a-zA-Z]{1,24}|var\(--[a-zA-Z0-9_-]+\))",
            value,
        )
    )


def _clean_node_values(data):
    values = {}
    for field in _NODE_FIELDS:
        if field in data:
            values[field] = data[field]
    if "name" in values:
        values["name"] = str(values["name"]).strip()
        if not values["name"] or len(values["name"]) > 160:
            raise ValueError("Name must contain 1 to 160 characters.")
    if "description" in values:
        values["description"] = str(values["description"]).strip()
        if len(values["description"]) > 4000:
            raise ValueError("Description must be at most 4000 characters.")
    for field in ("icon", "visual_style", "color"):
        if field in values:
            values[field] = str(values[field]).strip()
            limit = 80 if field != "color" else 32
            if len(values[field]) > limit:
                raise ValueError(f"{field.replace('_', ' ').title()} is too long.")
            if field == "color" and not _safe_color(values[field]):
                raise ValueError("Color must be a CSS color name, hex value, or CSS variable.")
    for field in ("map_x", "map_y"):
        if field in values:
            try:
                values[field] = float(values[field])
            except (TypeError, ValueError):
                raise ValueError(f"{field.replace('_', ' ').title()} must be a number.")
            if not 0 <= values[field] <= 100:
                raise ValueError(f"{field.replace('_', ' ').title()} must be between 0 and 100.")
    if "order_index" in values:
        try:
            values["order_index"] = int(values["order_index"])
        except (TypeError, ValueError):
            raise ValueError("Order must be a non-negative integer.")
        if values["order_index"] < 0:
            raise ValueError("Order must be a non-negative integer.")
    if "status" in values and values["status"] not in WORLD_STATUSES:
        raise ValueError("Choose a supported lesson status.")
    if "destination_type" in values:
        if not isinstance(values["destination_type"], str) or values["destination_type"] not in {
            "placeholder",
            "external",
            "internal",
        }:
            raise ValueError("Choose placeholder, external, or internal destination type.")
    if "destination_url" in values:
        values["destination_url"] = str(values["destination_url"]).strip()
        if len(values["destination_url"]) > 1200 or not _safe_destination(values["destination_url"]):
            raise ValueError("Destination must be an HTTP(S) URL or a local path beginning with /.")
    return values


@world_bp.post("/api/world/nodes")
def create_node():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="A JSON object is required."), 400
    node_type = data.get("type")
    parent_id = data.get("parent_id")
    with _engine().begin() as connection:
        if not _valid_parent(connection, node_type, parent_id):
            return jsonify(error="That node type cannot be placed under this parent."), 400
        if node_type != "lesson" and {
            "status",
            "destination_type",
            "destination_url",
        }.intersection(data):
            return jsonify(error="Lesson status and destination fields are only valid on lessons."), 400
        try:
            values = _clean_node_values(data)
        except ValueError as error:
            return jsonify(error=str(error)), 400
        if not values.get("name"):
            return jsonify(error="Name is required."), 400
        if node_type == "world":
            return jsonify(error="The world root cannot be duplicated."), 400
        now = _utcnow()
        node_id = f"{node_type}:{uuid.uuid4().hex}"
        values.update(
            id=node_id,
            type=node_type,
            parent_id=parent_id,
            description=values.get("description", ""),
            order_index=len(_siblings(connection, parent_id)),
            map_x=values.get("map_x", 50),
            map_y=values.get("map_y", 50),
            icon=values.get("icon", ""),
            visual_style=values.get("visual_style", node_type),
            color=values.get("color", ""),
            status=values.get("status", "NOT POPULATED" if node_type == "lesson" else None),
            destination_type=values.get(
                "destination_type", "placeholder" if node_type == "lesson" else None
            ),
            destination_url=values.get("destination_url", "" if node_type == "lesson" else None),
            created_at=now,
            updated_at=now,
        )
        _snapshot(connection)
        connection.execute(insert(world_nodes).values(**values))
        ordered_ids = _siblings(connection, parent_id)
        _normalize_order(connection, parent_id, ordered_ids)
    return jsonify(id=node_id), 201


def _descendant_ids(connection, node_id):
    children = {}
    for row in _rows(connection):
        children.setdefault(row["parent_id"], []).append(row["id"])
    result = []
    pending = [node_id]
    while pending:
        current = pending.pop()
        result.append(current)
        pending.extend(children.get(current, []))
    return result


def _is_descendant(connection, candidate_parent_id, node_id):
    return candidate_parent_id in _descendant_ids(connection, node_id)


@world_bp.patch("/api/world/nodes/<path:node_id>")
def update_node(node_id: str):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="A JSON object is required."), 400
    with _engine().begin() as connection:
        current = connection.execute(
            select(world_nodes).where(world_nodes.c.id == node_id)
        ).mappings().first()
        if not current:
            return jsonify(error="Location not found."), 404
        if current["type"] == "world":
            return jsonify(error="The world root cannot be moved or edited."), 400
        if current["type"] != "lesson" and {
            "status",
            "destination_type",
            "destination_url",
        }.intersection(data):
            return jsonify(error="Lesson status and destination fields are only valid on lessons."), 400
        try:
            values = _clean_node_values(data)
        except ValueError as error:
            return jsonify(error=str(error)), 400
        new_parent = values.get("parent_id", current["parent_id"])
        if not _valid_parent(connection, current["type"], new_parent):
            return jsonify(error="That node type cannot be placed under this parent."), 400
        if new_parent == node_id or _is_descendant(connection, new_parent, node_id):
            return jsonify(error="A location cannot be moved inside itself."), 400
        _snapshot(connection)
        old_parent = current["parent_id"]
        values["updated_at"] = _utcnow()
        connection.execute(
            update(world_nodes).where(world_nodes.c.id == node_id).values(**values)
        )
        if new_parent != old_parent:
            old_siblings = _siblings(connection, old_parent)
            _normalize_order(connection, old_parent, old_siblings)
        if "order_index" in values or new_parent != old_parent:
            siblings = _siblings(connection, new_parent, node_id)
            target_index = values.get("order_index", len(siblings))
            target_index = min(target_index, len(siblings))
            siblings.insert(target_index, node_id)
            _normalize_order(connection, new_parent, siblings)
    return jsonify(ok=True)


@world_bp.delete("/api/world/nodes/<path:node_id>")
def delete_node(node_id: str):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict) or data.get("confirm") is not True:
        return jsonify(error="Explicit confirmation is required."), 400
    with _engine().begin() as connection:
        node = connection.execute(
            select(world_nodes).where(world_nodes.c.id == node_id)
        ).mappings().first()
        if not node:
            return jsonify(error="Location not found."), 404
        if node["type"] == "world":
            return jsonify(error="The world root cannot be deleted."), 400
        descendants = _descendant_ids(connection, node_id)
        if len(descendants) > 10 and data.get("confirm_name") != node["name"]:
            return jsonify(
                error="Type the location name to confirm deletion of this large hierarchy.",
                requires_name=True,
                descendant_count=len(descendants),
            ), 409
        _snapshot(connection)
        connection.execute(
            delete(world_applications).where(
                world_applications.c.lesson_id.in_(descendants)
            )
        )
        connection.execute(delete(world_nodes).where(world_nodes.c.id.in_(descendants)))
        _normalize_order(connection, node["parent_id"], _siblings(connection, node["parent_id"]))
    return jsonify(deleted=len(descendants))


def _validate_import(payload):
    if not isinstance(payload, dict) or payload.get("version") != 1:
        raise ValueError("Import must be a version 1 world export.")
    nodes = payload.get("nodes")
    applications = payload.get("applications", [])
    if not isinstance(nodes, list) or not isinstance(applications, list):
        raise ValueError("Import must contain node and application lists.")
    node_map = {}
    for node in nodes:
        if not isinstance(node, dict):
            raise ValueError("Every node must be an object.")
        node_id = node.get("id")
        node_type = node.get("type")
        if not isinstance(node_id, str) or not node_id or len(node_id) > 120:
            raise ValueError("Every node needs a valid stable identifier.")
        if node_id in node_map:
            raise ValueError(f"Duplicate identifier: {node_id}")
        if not isinstance(node_type, str) or node_type not in _NODE_TYPES:
            raise ValueError(f"Invalid node type for {node_id}.")
        if node.get("parent_id") is not None and not isinstance(node.get("parent_id"), str):
            raise ValueError(f"Node {node_id} has an invalid parent identifier.")
        name = str(node.get("name", "")).strip()
        if not name or len(name) > 160:
            raise ValueError(f"Node {node_id} needs a name of at most 160 characters.")
        node_map[node_id] = {**node, "name": name}
    roots = [node for node in node_map.values() if node.get("parent_id") is None]
    if len(roots) != 1 or roots[0]["type"] != "world" or roots[0]["id"] != WORLD_ROOT_ID:
        raise ValueError("Import must contain the single configured world root.")
    for node_id, node in node_map.items():
        parent_id = node.get("parent_id")
        parent_type = node_map.get(parent_id, {}).get("type") if parent_id else None
        if node["type"] != "world" and parent_id not in node_map:
            raise ValueError(f"Node {node_id} has a missing parent.")
        if parent_type not in _ALLOWED_PARENTS[node["type"]]:
            raise ValueError(f"Node {node_id} has an invalid parent type.")
        if node["type"] == "lesson" and node.get("status") not in WORLD_STATUSES:
            raise ValueError(f"Lesson {node_id} has an invalid status.")
        if node["type"] != "lesson" and any(
            node.get(field) is not None
            for field in ("status", "destination_type", "destination_url")
        ):
            raise ValueError(f"Non-lesson node {node_id} cannot have lesson settings.")
        if node["type"] == "lesson":
            destination_type = node.get("destination_type", "placeholder")
            if not isinstance(destination_type, str) or destination_type not in {
                "placeholder",
                "external",
                "internal",
            }:
                raise ValueError(f"Lesson {node_id} has an invalid destination type.")
            if not _safe_destination(node.get("destination_url", "")):
                raise ValueError(f"Lesson {node_id} has an unsafe destination.")
        if not _safe_color(str(node.get("color", ""))):
            raise ValueError(f"Node {node_id} has an invalid color.")
        for field in ("map_x", "map_y"):
            try:
                value = float(node.get(field, 50))
            except (TypeError, ValueError):
                raise ValueError(f"Node {node_id} has an invalid map position.")
            if not 0 <= value <= 100:
                raise ValueError(f"Node {node_id} has an invalid map position.")
        try:
            order_index = int(node.get("order_index", 0))
        except (TypeError, ValueError):
            raise ValueError(f"Node {node_id} has an invalid order.")
        if order_index < 0:
            raise ValueError(f"Node {node_id} has an invalid order.")
        if len(str(node.get("description", ""))) > 4000:
            raise ValueError(f"Node {node_id} has an oversized description.")
    for node_id in node_map:
        seen = set()
        current = node_id
        while current is not None:
            if current in seen:
                raise ValueError("Import contains a hierarchy cycle.")
            seen.add(current)
            current = node_map[current].get("parent_id")
    app_ids = set()
    for app in applications:
        if not isinstance(app, dict):
            raise ValueError("Every application must be an object.")
        app_id = app.get("id")
        lesson_id = app.get("lesson_id")
        if not isinstance(lesson_id, str):
            raise ValueError(f"Application {app_id} needs a lesson identifier.")
        lesson = node_map.get(lesson_id)
        if not isinstance(app_id, str) or not app_id or app_id in app_ids:
            raise ValueError("Every application needs a unique identifier.")
        if not lesson or lesson["type"] != "lesson":
            raise ValueError(f"Application {app_id} must belong to a lesson.")
        if not str(app.get("name", "")).strip():
            raise ValueError(f"Application {app_id} needs a name.")
        if len(app_id) > 120 or len(str(app["name"])) > 160:
            raise ValueError(f"Application {app_id} has an oversized identifier or name.")
        if not _safe_destination(app.get("destination", "")):
            raise ValueError(f"Application {app_id} has an unsafe destination.")
        if len(str(app.get("destination", ""))) > 1200:
            raise ValueError(f"Application {app_id} has an oversized destination.")
        integration_method = app.get("integration_method", "link")
        if not isinstance(integration_method, str) or integration_method not in {
            "link",
            "iframe",
            "same_window",
            "new_tab",
            "internal_route",
        }:
            raise ValueError(f"Application {app_id} has an invalid integration method.")
        if not isinstance(app.get("active", False), bool):
            raise ValueError(f"Application {app_id} has an invalid active state.")
        app_ids.add(app_id)
    return list(node_map.values()), applications


@world_bp.get("/api/world/export")
def export_world():
    with _engine().connect() as connection:
        payload = {
            "version": 1,
            "nodes": [_jsonable(row) for row in _rows(connection)],
            "applications": [_jsonable(row) for row in _application_rows(connection)],
        }
    response = make_response(json.dumps(payload, ensure_ascii=False, indent=2))
    response.headers["Content-Type"] = "application/json; charset=utf-8"
    response.headers["Content-Disposition"] = 'attachment; filename="city-of-cities-world.json"'
    return response


@world_bp.post("/api/world/import")
def import_world():
    payload = request.get_json(silent=True)
    try:
        nodes, applications = _validate_import(payload)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    now = _utcnow()
    with _engine().begin() as connection:
        _snapshot(connection)
        connection.execute(delete(world_applications))
        connection.execute(delete(world_nodes))
        connection.execute(
            insert(world_nodes),
            [
                {
                    "id": node["id"],
                    "type": node["type"],
                    "parent_id": node.get("parent_id"),
                    "name": node["name"],
                    "description": str(node.get("description", ""))[:4000],
                    "order_index": int(node.get("order_index", 0)),
                    "map_x": float(node.get("map_x", 50)),
                    "map_y": float(node.get("map_y", 50)),
                    "icon": str(node.get("icon", ""))[:80],
                    "visual_style": str(node.get("visual_style", node["type"]))[:80],
                    "color": str(node.get("color", ""))[:32],
                    "status": node.get("status"),
                    "destination_type": node.get("destination_type"),
                    "destination_url": node.get("destination_url"),
                    "created_at": now,
                    "updated_at": now,
                }
                for node in nodes
            ],
        )
        if applications:
            connection.execute(
                insert(world_applications),
                [
                    {
                        "id": app["id"],
                        "lesson_id": app["lesson_id"],
                        "name": str(app["name"])[:160],
                        "application_type": str(app.get("application_type", ""))[:80],
                        "destination": str(app.get("destination", ""))[:1200],
                        "integration_method": str(app.get("integration_method", "link"))[:40],
                        "display_label": str(app.get("display_label", ""))[:120],
                        "active": bool(app.get("active", False)),
                        "order_index": max(0, int(app.get("order_index", 0))),
                        "created_at": now,
                        "updated_at": now,
                    }
                    for app in applications
                ],
            )
    return jsonify(ok=True, node_count=len(nodes), application_count=len(applications))


@world_bp.post("/api/world/undo")
def undo_world():
    with _engine().begin() as connection:
        revision = connection.execute(
            select(world_revisions)
            .order_by(world_revisions.c.id.desc())
            .limit(1)
        ).mappings().first()
        if not revision:
            return jsonify(error="There are no saved changes to undo."), 404
        snapshot = json.loads(revision["snapshot_json"])
        connection.execute(delete(world_applications))
        connection.execute(delete(world_nodes))
        now = _utcnow()
        connection.execute(
            insert(world_nodes),
            [
                {
                    **{key: value for key, value in node.items() if key not in {"created_at", "updated_at"}},
                    "created_at": now,
                    "updated_at": now,
                }
                for node in snapshot["nodes"]
            ],
        )
        if snapshot["applications"]:
            connection.execute(
                insert(world_applications),
                [
                    {
                        **{key: value for key, value in app.items() if key not in {"created_at", "updated_at"}},
                        "created_at": now,
                        "updated_at": now,
                    }
                    for app in snapshot["applications"]
                ],
            )
        connection.execute(
            delete(world_revisions).where(world_revisions.c.id == revision["id"])
        )
    return jsonify(ok=True)


def _application_values(data):
    name = str(data.get("name", "")).strip()
    if not name or len(name) > 160:
        raise ValueError("Application name must contain 1 to 160 characters.")
    destination = str(data.get("destination", "")).strip()
    if len(destination) > 1200 or not _safe_destination(destination):
        raise ValueError("Destination must be an HTTP(S) URL or a local path beginning with /.")
    if not isinstance(data.get("active", False), bool):
        raise ValueError("Application active state must be a boolean.")
    method = str(data.get("integration_method", "link")).strip()
    if method not in {"link", "iframe", "same_window", "new_tab", "internal_route"}:
        raise ValueError("Choose a supported integration method.")
    try:
        order = int(data.get("order_index", 0))
    except (TypeError, ValueError):
        raise ValueError("Application order must be a non-negative integer.")
    if order < 0:
        raise ValueError("Application order must be a non-negative integer.")
    return {
        "name": name,
        "application_type": str(data.get("application_type", "")).strip()[:80],
        "destination": destination,
        "integration_method": method,
        "display_label": str(data.get("display_label", "")).strip()[:120],
        "active": data.get("active", False),
        "order_index": order,
    }


@world_bp.post("/api/world/nodes/<path:node_id>/applications")
def create_application(node_id: str):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="A JSON object is required."), 400
    try:
        values = _application_values(data)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    with _engine().begin() as connection:
        node_type = connection.execute(
            select(world_nodes.c.type).where(world_nodes.c.id == node_id)
        ).scalar_one_or_none()
        if node_type != "lesson":
            return jsonify(error="Applications can only be connected to lesson placeholders."), 400
        now = _utcnow()
        app_id = "application:" + uuid.uuid4().hex
        values.update(
            id=app_id,
            lesson_id=node_id,
            created_at=now,
            updated_at=now,
        )
        _snapshot(connection)
        connection.execute(insert(world_applications).values(**values))
    return jsonify(id=app_id), 201


@world_bp.patch("/api/world/applications/<path:app_id>")
def update_application(app_id: str):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data:
        return jsonify(error="Application fields are required."), 400
    unknown = set(data) - _APPLICATION_FIELDS
    if unknown:
        return jsonify(error="Unsupported application field."), 400
    with _engine().begin() as connection:
        existing = connection.execute(
            select(world_applications).where(world_applications.c.id == app_id)
        ).mappings().first()
        if not existing:
            return jsonify(error="Application not found."), 404
        values = {**dict(existing), **data}
        try:
            clean = _application_values(values)
        except ValueError as error:
            return jsonify(error=str(error)), 400
        _snapshot(connection)
        clean["updated_at"] = _utcnow()
        connection.execute(
            update(world_applications)
            .where(world_applications.c.id == app_id)
            .values(**clean)
        )
    return jsonify(ok=True)


@world_bp.delete("/api/world/applications/<path:app_id>")
def delete_application(app_id: str):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict) or data.get("confirm") is not True:
        return jsonify(error="Explicit confirmation is required."), 400
    with _engine().begin() as connection:
        exists = connection.execute(
            select(world_applications.c.id).where(world_applications.c.id == app_id)
        ).first()
        if not exists:
            return jsonify(error="Application not found."), 404
        _snapshot(connection)
        connection.execute(
            delete(world_applications).where(world_applications.c.id == app_id)
        )
    return jsonify(ok=True)
