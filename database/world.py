from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    insert,
    select,
)
from sqlalchemy.engine import Engine


WORLD_ROOT_ID = "world:english-language"
WORLD_STATUSES = (
    "NOT POPULATED",
    "IN DEVELOPMENT",
    "READY",
    "LINKED TO GAME",
    "ACTIVE",
)
_WORLD_METADATA = MetaData()
world_nodes = Table(
    "world_nodes",
    _WORLD_METADATA,
    Column("id", String(120), primary_key=True),
    Column("type", String(24), nullable=False, index=True),
    Column("parent_id", String(120), ForeignKey("world_nodes.id"), nullable=True),
    Column("name", String(160), nullable=False),
    Column("description", Text, nullable=False, default=""),
    Column("order_index", Integer, nullable=False, default=0),
    Column("map_x", Float, nullable=False, default=50),
    Column("map_y", Float, nullable=False, default=50),
    Column("icon", String(80), nullable=False, default=""),
    Column("visual_style", String(80), nullable=False, default=""),
    Column("color", String(32), nullable=False, default=""),
    Column("status", String(32), nullable=True),
    Column("destination_type", String(24), nullable=True),
    Column("destination_url", String(1200), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("order_index >= 0", name="ck_world_nodes_order"),
    CheckConstraint("map_x >= 0 AND map_x <= 100", name="ck_world_nodes_map_x"),
    CheckConstraint("map_y >= 0 AND map_y <= 100", name="ck_world_nodes_map_y"),
)
world_applications = Table(
    "world_applications",
    _WORLD_METADATA,
    Column("id", String(120), primary_key=True),
    Column("lesson_id", String(120), ForeignKey("world_nodes.id"), nullable=False),
    Column("name", String(160), nullable=False),
    Column("application_type", String(80), nullable=False, default=""),
    Column("destination", String(1200), nullable=False, default=""),
    Column("integration_method", String(40), nullable=False, default="link"),
    Column("display_label", String(120), nullable=False, default=""),
    Column("active", Boolean, nullable=False, default=False),
    Column("order_index", Integer, nullable=False, default=0),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("order_index >= 0", name="ck_world_applications_order"),
)
world_revisions = Table(
    "world_revisions",
    _WORLD_METADATA,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("snapshot_json", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def initialize_world_database(engine: Engine) -> None:
    """Create world tables and add any seeded locations not already present."""
    _WORLD_METADATA.create_all(engine)
    seed_path = Path(__file__).with_name("world_seed.json")
    seed = json.loads(seed_path.read_text(encoding="utf-8"))
    with engine.begin() as connection:
        existing_ids = set(connection.execute(select(world_nodes.c.id)).scalars())
        catalog = Table("lessons_catalog", MetaData(), autoload_with=connection)
        available_lessons = set(
            connection.execute(select(catalog.c.table_name)).scalars()
        )
        timestamp = _now()
        nodes = []
        for row in seed["nodes"]:
            if row["id"] in existing_ids:
                continue
            if row.get("destination_type") == "internal":
                prefix = "/lessons/"
                destination = row.get("destination_url", "")
                lesson_table = destination[len(prefix):] if destination.startswith(prefix) else ""
                if "/" in lesson_table or lesson_table not in available_lessons:
                    continue
            nodes.append({
                **row,
                "status": row.get("status"),
                "destination_type": row.get("destination_type"),
                "destination_url": row.get("destination_url"),
                "created_at": timestamp,
                "updated_at": timestamp,
            })
        if nodes:
            connection.execute(insert(world_nodes), nodes)
