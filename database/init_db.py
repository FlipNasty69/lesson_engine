from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    delete,
    func,
    insert,
    inspect,
    select,
    text,
    update,
)
from sqlalchemy.engine import Engine
from openpyxl import load_workbook

from database.world import initialize_world_database


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATABASE_PATH = PROJECT_ROOT / "database" / "lesson_dashboard.sqlite3"
_LOGGER = logging.getLogger(__name__)
_DISCLOSURE_LESSONS = (
    "lesson_61_01_disclosure_markers",
    "lesson_61_02_disclosure_markers",
    "lesson_61_03_disclosure_markers",
    "lesson_61_04_disclosure_markers",
    "lesson_61_05_disclosure_markers",
)


def _database_path(path: str | os.PathLike | None = None) -> Path:
    return Path(path) if path is not None else DEFAULT_DATABASE_PATH


def _metadata() -> tuple[MetaData, Table, Table, Table]:
    metadata = MetaData()
    catalog = Table(
        "lessons_catalog",
        metadata,
        Column("table_name", String(80), primary_key=True),
        Column("title", String(160), nullable=False),
        Column("description", Text, nullable=False),
        Column("order_index", Integer, nullable=False, unique=True),
        Column(
            "lesson_type",
            String(16),
            nullable=False,
            default="course",
            server_default=text("'course'"),
        ),
        Column("map_order", Integer, nullable=True),
        Column("map_x", Float, nullable=True),
        Column("map_y", Float, nullable=True),
    )
    specifications = Table(
        "column_specifications",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("column_name", String(80), nullable=False, unique=True),
        Column("data_role", String(32), nullable=False),
        Column("render_zone", String(32), nullable=False),
        Column("specs_json", Text, nullable=False, default="{}"),
    )
    progress = Table(
        "user_progress",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("user_id", String(80), nullable=False),
        Column("lesson_table", String(80), nullable=False),
        Column("row_id", Integer, nullable=False),
        Column("score", Float, nullable=False, default=0),
        Column("xp", Integer, nullable=False, default=0),
        Column("completed", Boolean, nullable=False, default=False),
        Column("activity_completed", Boolean, nullable=False, default=False),
        Column("completed_at", DateTime, nullable=True),
        Column("updated_at", DateTime, nullable=False),
        UniqueConstraint("user_id", "lesson_table", "row_id", name="uq_user_lesson_row"),
    )
    return metadata, catalog, specifications, progress


def _sample_tables(metadata: MetaData) -> tuple[Table, Table]:
    foundations = Table(
        "lesson_foundations",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("title", String(160), nullable=False),
        Column("intro_video", String(500), nullable=False),
        Column("target_phrase", Text, nullable=False),
        Column("translation_hint", Text, nullable=False),
        Column("slow_audio", String(500), nullable=False),
        Column("activity_link", String(500), nullable=True),
        Column("step_timing", Text, nullable=False),
    )
    travel = Table(
        "lesson_travel",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("section_title", String(160), nullable=False),
        Column("scene_image", String(500), nullable=False),
        Column("target_phrase", Text, nullable=False),
        Column("audio_example", String(500), nullable=False),
        Column("transcript_hint", Text, nullable=False),
        Column("activity_link", String(500), nullable=True),
        Column("step_timing", Text, nullable=False),
    )
    return foundations, travel


def _module_one_table(metadata: MetaData) -> Table:
    return Table(
        "lesson_1",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("section_title", String(160)),
        Column("audio_example", String(500)),
        Column("feliponetica", Text),
        Column("target_phrase", Text),
        Column("spanish_text", Text),
        Column("explanation_es", Text),
        Column("prompt_audio", String(500)),
        Column("prompt_en", Text),
        Column("prompt_feliponetica", Text),
        Column("prompt_es", Text),
        Column("speaking_route", String(300)),
        Column("test_check_audio", String(500)),
        Column("test_check_en", Text),
        Column("test_check_feliponetica", Text),
        Column("yes_no_buttons", Text),
        Column("recoding_button", String(32)),
        Column("step_timing", Text),
        Column("callendar_route", String(500)),
    )


def _call_scheduler_tables() -> tuple[MetaData, Table, Table]:
    metadata = MetaData()
    state = Table(
        "student_call_state",
        metadata,
        Column("user_id", String(80), primary_key=True),
        Column("can_book_call", Boolean, nullable=False, default=False),
        Column("has_active_call", Boolean, nullable=False, default=False),
        Column("completed_lessons_json", Text, nullable=False, default="[]"),
        Column("updated_at", DateTime, nullable=False),
    )
    bookings = Table(
        "student_call_bookings",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("user_id", String(80), nullable=False, unique=True),
        Column("event_id", String(300), nullable=False, unique=True),
        Column("starts_at", String(80), nullable=False, unique=True),
        Column("phone", String(40), nullable=False),
        Column("student_name", String(160), nullable=False),
        Column("completed_lessons_json", Text, nullable=False, default="[]"),
        Column("created_at", DateTime, nullable=False),
    )
    return metadata, state, bookings


def _ensure_module_one_columns(engine: Engine) -> None:
    columns = {column["name"] for column in inspect(engine).get_columns("lesson_1")}
    additions = {
        "section_title": "VARCHAR(160)",
        "audio_example": "VARCHAR(500)",
        "feliponetica": "TEXT",
        "target_phrase": "TEXT",
        "spanish_text": "TEXT",
        "explanation_es": "TEXT",
        "prompt_audio": "VARCHAR(500)",
        "prompt_en": "TEXT",
        "prompt_feliponetica": "TEXT",
        "prompt_es": "TEXT",
        "speaking_route": "VARCHAR(300)",
        "test_check_audio": "VARCHAR(500)",
        "test_check_en": "TEXT",
        "test_check_feliponetica": "TEXT",
        "yes_no_buttons": "TEXT",
        "recoding_button": "VARCHAR(32)",
        "step_timing": "TEXT",
        "callendar_route": "VARCHAR(500)",
    }
    quote = engine.dialect.identifier_preparer.quote
    with engine.begin() as connection:
        for name, definition in additions.items():
            if name not in columns:
                connection.execute(
                    text(
                        f"ALTER TABLE {quote('lesson_1')} "
                        f"ADD COLUMN {quote(name)} {definition}"
                    )
                )


def _module_one_rows() -> list[dict]:
    workbook_path = PROJECT_ROOT / "lesson_tables_master.xlsx"
    workbook = load_workbook(workbook_path, data_only=True, read_only=True)
    if "Module_1" not in workbook.sheetnames:
        raise ValueError(f"{workbook_path} does not contain a Module_1 sheet.")
    worksheet = workbook["Module_1"]
    headers = [str(value).strip() if value is not None else "" for value in next(
        worksheet.iter_rows(min_row=1, max_row=1, values_only=True)
    )]
    rows = []
    for values in worksheet.iter_rows(min_row=2, values_only=True):
        source = dict(zip(headers, values))
        if source.get("id") in (None, ""):
            continue
        row = {}
        for column_name in _MODULE_ONE_COLUMNS:
            value = source.get(column_name)
            if value is None or (
                isinstance(value, str) and value.strip().lower() == "null"
            ):
                value = None
            elif isinstance(value, str):
                value = value.replace("\ufffd", "…").strip() or None
            row[column_name] = value
        row["id"] = int(row["id"])
        rows.append(row)
    workbook.close()
    _normalize_module_one_ask_steps(rows)
    return rows


def _normalize_module_one_ask_steps(rows: list[dict]) -> None:
    rows_by_id = {row["id"]: row for row in rows}
    instruction = rows_by_id.get(24)
    ask = rows_by_id.get(25)
    if not instruction or not ask:
        return
    source_is_ask = (
        str(instruction.get("section_title") or "").strip().lower()
        == "ask nickname"
    )
    target_is_ask = str(ask.get("section_title") or "").strip().lower().startswith(
        "ask"
    )
    if not source_is_ask and not target_is_ask:
        return

    answer_audio = (
        ask.get("test_check_audio")
        or instruction.get("test_check_audio")
        or instruction.get("prompt_audio")
    )
    answer_text = ask.get("test_check_en") or instruction.get("test_check_en")
    answer_pronunciation = ask.get("test_check_feliponetica") or instruction.get(
        "test_check_feliponetica"
    )

    instruction.update(
        section_title="instruction",
        explanation_es="Y ahora tú pregunta por el apodo",
        prompt_audio=None,
        prompt_en=None,
        prompt_feliponetica=None,
        prompt_es=None,
        test_check_audio=None,
        test_check_en=None,
        test_check_feliponetica=None,
        yes_no_buttons=None,
        recoding_button=None,
    )
    ask.update(
        section_title="ask nickname",
        explanation_es=None,
        prompt_audio=None,
        prompt_en=None,
        prompt_feliponetica=None,
        prompt_es=None,
        test_check_audio=answer_audio,
        test_check_en=answer_text,
        test_check_feliponetica=answer_pronunciation,
        yes_no_buttons=None,
        recoding_button="true",
    )


_MODULE_ONE_COLUMNS = (
    "id",
    "section_title",
    "audio_example",
    "feliponetica",
    "target_phrase",
    "spanish_text",
    "explanation_es",
    "prompt_audio",
    "prompt_en",
    "prompt_feliponetica",
    "prompt_es",
    "speaking_route",
    "test_check_audio",
    "test_check_en",
    "test_check_feliponetica",
    "yes_no_buttons",
    "recoding_button",
    "step_timing",
    "callendar_route",
)


GRAMMAR_CITIES = [
    {
        "table_name": "lesson_grammar_determiner",
        "title": "Determiner",
        "description": "Words that introduce nouns and show which one, whose, or how many.",
        "map_order": 1,
        "map_x": 18,
        "map_y": 38,
        "parts": [
            ("Articles", "Use a, an, and the to introduce nouns.", "a book · an apple · the moon", "Usa a, an y the para introducir sustantivos."),
            ("Demonstratives", "Point to a specific person or thing.", "this pen · that house · these shoes", "Señalan a una persona o cosa específica."),
            ("Possessives", "Show who something belongs to.", "my bag · your idea · their car", "Indican a quién pertenece algo."),
            ("Quantifiers", "Show an amount or number.", "some water · many people · a few minutes", "Indican una cantidad o un número."),
        ],
    },
    {
        "table_name": "lesson_grammar_adjective",
        "title": "Adjective",
        "description": "Words that describe or give more information about nouns and pronouns.",
        "map_order": 2,
        "map_x": 50,
        "map_y": 38,
        "parts": [
            ("Describing qualities", "Describe what a person, place, or thing is like.", "a quiet room · a friendly neighbor", "Describen cómo es una persona, un lugar o una cosa."),
            ("Order of adjectives", "Place common adjective types in a natural order.", "a small old wooden box", "Coloca los tipos comunes de adjetivos en un orden natural."),
            ("Comparatives", "Compare two people or things.", "This road is wider than that one.", "Comparan a dos personas o cosas."),
            ("Superlatives", "Identify the most or least within a group.", "It is the tallest building here.", "Identifican quién o qué tiene la cualidad en mayor o menor grado dentro de un grupo."),
        ],
    },
    {
        "table_name": "lesson_grammar_noun",
        "title": "Noun",
        "description": "Words for people, places, things, ideas, and events.",
        "map_order": 3,
        "map_x": 82,
        "map_y": 38,
        "parts": [
            ("Common and proper nouns", "Name general things or particular names.", "river · the Nile · teacher · Ms. Lee", "Nombran cosas en general o nombres específicos."),
            ("Count and noncount nouns", "Tell whether something can be counted directly.", "three coins · some rice", "Indican si algo se puede contar directamente."),
            ("Singular and plural", "Name one or more than one.", "one child · two children", "Nombran una cosa o más de una."),
            ("Possessive nouns", "Use nouns to show ownership or connection.", "the student's desk · the dogs' toys", "Muestran posesión o relación usando sustantivos."),
        ],
    },
    {
        "table_name": "lesson_grammar_pronoun",
        "title": "Pronoun",
        "description": "Words that stand in for nouns and help connect ideas.",
        "map_order": 4,
        "map_x": 50,
        "map_y": 11,
        "parts": [
            ("Subject pronouns", "Use these for the person or thing doing the action.", "I called; she answered; they arrived.", "Se usan para la persona o cosa que realiza la acción."),
            ("Object pronouns", "Use these for the person or thing receiving an action.", "Call me; I saw him; we invited them.", "Se usan para la persona o cosa que recibe la acción."),
            ("Possessive pronouns", "Show ownership without repeating the noun.", "This seat is mine; that one is theirs.", "Muestran posesión sin repetir el sustantivo."),
            ("Reflexive pronouns", "Refer back to the subject of the sentence.", "She taught herself; we made it ourselves.", "Se refieren nuevamente al sujeto de la oración."),
        ],
    },
    {
        "table_name": "lesson_grammar_verb",
        "title": "Verb",
        "description": "Words that express actions, states, and events.",
        "map_order": 5,
        "map_x": 50,
        "map_y": 59,
        "parts": [
            ("Action and linking verbs", "Show what someone does or what something is.", "They dance. · The soup smells good.", "Expresan lo que alguien hace o cómo es algo."),
            ("Verb tenses", "Place actions and states in time.", "I work. · I worked. · I will work.", "Sitúan acciones y estados en el tiempo."),
            ("Helping verbs", "Build questions, negatives, and verb phrases.", "Do you know? · She has finished.", "Forman preguntas, negaciones y frases verbales."),
            ("Modal verbs", "Express ability, possibility, advice, or obligation.", "can swim · might rain · should rest", "Expresan capacidad, posibilidad, consejo u obligación."),
        ],
    },
    {
        "table_name": "lesson_grammar_adverb",
        "title": "Adverb",
        "description": "Words that modify verbs, adjectives, other adverbs, or whole sentences.",
        "map_order": 6,
        "map_x": 50,
        "map_y": 77,
        "parts": [
            ("Manner", "Explain how an action happens.", "She spoke softly.", "Explican cómo ocurre una acción."),
            ("Time and place", "Say when or where something happens.", "We will meet tomorrow outside.", "Indican cuándo o dónde ocurre algo."),
            ("Frequency", "Show how often something happens.", "He usually walks to work.", "Indican con qué frecuencia ocurre algo."),
            ("Degree", "Show intensity or extent.", "The tea is very hot.", "Indican intensidad o grado."),
        ],
    },
    {
        "table_name": "lesson_grammar_conjunction",
        "title": "Conjunction",
        "description": "Words that join words, phrases, and clauses.",
        "map_order": 7,
        "map_x": 50,
        "map_y": 95,
        "parts": [
            ("Coordinating conjunctions", "Join parts with equal importance.", "tea and toast · tired but happy", "Unen elementos con la misma importancia."),
            ("Subordinating conjunctions", "Connect a dependent idea to a main clause.", "I stayed inside because it rained.", "Conectan una idea dependiente con una oración principal."),
            ("Correlative conjunctions", "Use a paired set to connect matching ideas.", "either today or tomorrow", "Usan pares de palabras para conectar ideas relacionadas."),
            ("Conjunctions in sentences", "Choose a connector that makes the relationship clear.", "We can walk, or we can take the bus.", "Elige un conector que deje clara la relación entre las ideas."),
        ],
    },
]


def _ensure_catalog_columns(engine: Engine) -> None:
    columns = {column["name"] for column in inspect(engine).get_columns("lessons_catalog")}
    additions = {
        "lesson_type": "VARCHAR(16) NOT NULL DEFAULT 'course'",
        "map_order": "INTEGER",
        "map_x": "FLOAT",
        "map_y": "FLOAT",
    }
    quote = engine.dialect.identifier_preparer.quote
    with engine.begin() as connection:
        for name, definition in additions.items():
            if name not in columns:
                connection.execute(
                    text(
                        f"ALTER TABLE {quote('lessons_catalog')} "
                        f"ADD COLUMN {quote(name)} {definition}"
                    )
                )


def _ensure_activity_link_columns(
    engine: Engine, additional_tables: tuple[str, ...] = ()
) -> None:
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    quote = engine.dialect.identifier_preparer.quote
    with engine.connect() as connection:
        catalog_names = connection.execute(
            text("SELECT table_name FROM lessons_catalog")
        ).scalars().all()
    catalog_names = set(catalog_names) | set(additional_tables)
    with engine.begin() as connection:
        for table_name in catalog_names:
            if table_name not in tables:
                continue
            columns = {column["name"] for column in inspector.get_columns(table_name)}
            if "activity_link" not in columns:
                connection.execute(
                    text(
                        f"ALTER TABLE {quote(table_name)} "
                        f"ADD COLUMN {quote('activity_link')} VARCHAR(500)"
                    )
                )


def _remove_legacy_grammar_map(engine: Engine) -> None:
    table_names = (
        "lesson_grammar_determiner",
        "lesson_grammar_adjective",
        "lesson_grammar_noun",
        "lesson_grammar_pronoun",
        "lesson_grammar_verb",
        "lesson_grammar_adverb",
        "lesson_grammar_conjunction",
    )
    _, catalog, _, progress = _metadata()
    with engine.begin() as connection:
        connection.execute(
            delete(progress).where(progress.c.lesson_table.in_(table_names))
        )
        connection.execute(
            delete(catalog).where(catalog.c.lesson_type == "grammar_map")
        )

    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    quote = engine.dialect.identifier_preparer.quote
    with engine.begin() as connection:
        for table_name in table_names:
            if table_name in existing_tables:
                connection.execute(text(f"DROP TABLE {quote(table_name)}"))


def _make_disclosure_lessons_independent(engine: Engine) -> None:
    _, catalog, _, _ = _metadata()
    with engine.begin() as connection:
        connection.execute(
            update(catalog)
            .where(catalog.c.table_name.in_(_DISCLOSURE_LESSONS))
            .values(
                lesson_type="independent",
                map_order=None,
                map_x=None,
                map_y=None,
            )
        )


def initialize_database(path: str | os.PathLike | None = None) -> Engine:
    """Create the catalog, schema registry, progress store, and sample lessons."""
    database_path = _database_path(path)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine("sqlite:///" + str(database_path).replace("\\", "/"), future=True)
    metadata, catalog, specifications, progress = _metadata()
    foundations, travel = _sample_tables(metadata)
    module_one = _module_one_table(metadata)
    call_metadata, _, _ = _call_scheduler_tables()
    metadata.create_all(engine)
    call_metadata.create_all(engine)
    _ensure_catalog_columns(engine)
    _ensure_module_one_columns(engine)
    _remove_legacy_grammar_map(engine)
    _ensure_activity_link_columns(
        engine, ("lesson_foundations", "lesson_travel")
    )

    lesson_specs = [
        ("id", "ignore", "header", {}),
        ("title", "text_primary", "header", {"css_modifier": "hero-text"}),
        ("section_title", "text_primary", "header", {"css_modifier": "hero-text"}),
        (
            "intro_video",
            "video",
            "media_stage",
            {"autoplay": False, "media_controls": True},
        ),
        ("scene_image", "image", "media_stage", {"alt": "Lesson scene"}),
        ("target_phrase", "text_primary", "body", {"css_modifier": "target-phrase"}),
        ("prompt_en", "text_primary", "body", {"css_modifier": "lesson-prompt"}),
        ("feliponetica", "text_secondary", "body", {}),
        ("prompt_feliponetica", "text_secondary", "body", {}),
        ("translation_hint", "text_secondary", "body", {}),
        ("explanation_es", "text_secondary", "body", {}),
        ("spanish_text", "text_secondary", "body", {}),
        ("prompt_es", "text_secondary", "body", {}),
        ("transcript_hint", "text_secondary", "body", {}),
        ("slow_audio", "audio", "media_stage", {"autoplay": False}),
        ("audio_example", "audio", "media_stage", {"autoplay": False}),
        ("prompt_audio", "audio", "media_stage", {"autoplay": False}),
        ("minigame_route", "ignore", "footer_action", {}),
        ("speaking_route", "ignore", "footer_action", {}),
        ("activity_link", "app_link", "footer_action", {"label": "Optional activity"}),
        ("step_timing", "timing_rule", "footer_action", {}),
        ("test_check_audio", "audio", "media_stage", {"autoplay": False}),
        ("test_check_en", "text_primary", "body", {}),
        ("test_check_feliponetica", "text_secondary", "body", {}),
        ("yes_no_buttons", "interaction", "footer_action", {}),
        ("recoding_button", "interaction", "footer_action", {}),
        ("callendar_route", "interaction", "footer_action", {}),
    ]

    with engine.begin() as connection:
        for column_name, data_role, render_zone, specs in lesson_specs:
            exists = connection.execute(
                select(specifications.c.id).where(
                    specifications.c.column_name == column_name
                )
            ).first()
            if not exists:
                connection.execute(
                    insert(specifications).values(
                        column_name=column_name,
                        data_role=data_role,
                        render_zone=render_zone,
                        specs_json=json.dumps(specs),
                    )
                )
            elif column_name in {
                "minigame_route",
                "speaking_route",
                "activity_link",
                "prompt_en",
                "feliponetica",
                "prompt_feliponetica",
                "prompt_audio",
                "test_check_audio",
                "test_check_en",
                "test_check_feliponetica",
                "yes_no_buttons",
                "recoding_button",
                "callendar_route",
            }:
                connection.execute(
                    update(specifications)
                    .where(specifications.c.column_name == column_name)
                    .values(
                        data_role=data_role,
                        render_zone=render_zone,
                        specs_json=json.dumps(specs),
                    )
                )

        catalog_is_empty = (
            connection.execute(select(catalog.c.table_name).limit(1)).first() is None
        )
        for row in (
            {
                "table_name": "lesson_foundations",
                "title": "First Conversations",
                "description": "Say hello and introduce yourself in Spanish.",
                "order_index": 1,
            },
            {
                "table_name": "lesson_travel",
                "title": "At the Cafe",
                "description": "Order a drink and ask a simple question.",
                "order_index": 2,
            },
        ):
            if catalog_is_empty:
                exists = connection.execute(
                    select(catalog.c.table_name).where(
                        catalog.c.table_name == row["table_name"]
                    )
                ).first()
                if not exists:
                    connection.execute(insert(catalog).values(**row))

        module_lesson_exists = connection.execute(
            select(catalog.c.table_name).where(
                catalog.c.table_name == "lesson_1"
            )
        ).first()
        if not module_lesson_exists:
            first_order = connection.execute(
                select(func.min(catalog.c.order_index))
            ).scalar_one()
            connection.execute(
                insert(catalog).values(
                    table_name="lesson_1",
                    title="First Introductions",
                    description="Listen, repeat, and record your first introductions.",
                    order_index=(first_order - 1) if first_order is not None else 1,
                    lesson_type="course",
                )
            )

        try:
            module_rows = _module_one_rows()
        except PermissionError:
            if connection.execute(select(module_one.c.id).limit(1)).first() is None:
                raise
            _LOGGER.warning(
                "Could not refresh Lesson 1 from %s; the workbook may be open or "
                "unreadable. Using the previously imported lesson data.",
                PROJECT_ROOT / "lesson_tables_master.xlsx",
            )
        else:
            for row in module_rows:
                values = {name: value for name, value in row.items() if name != "id"}
                result = connection.execute(
                    update(module_one)
                    .where(module_one.c.id == row["id"])
                    .values(**values)
                )
                if result.rowcount == 0:
                    connection.execute(insert(module_one).values(**row))

        if catalog_is_empty and connection.execute(
            select(foundations.c.id).limit(1)
        ).first() is None:
            connection.execute(
                insert(foundations),
                [
                    {
                        "id": 1,
                        "title": "Listen and Notice",
                        "intro_video": "https://interactive-examples.mdn.mozilla.net/media/cc0-videos/flower.mp4",
                        "target_phrase": "Hola, ¿cómo estás?",
                        "translation_hint": "Hello, how are you?",
                        "slow_audio": "https://www.soundhelix.com/examples/mp3/SoundHelix-Song-1.mp3",
                        "activity_link": None,
                        "step_timing": json.dumps(
                            {
                                "audio_delay_ms": 400,
                                "reveal_text_at_ms": 900,
                                "auto_advance_ms": 0,
                                "lock_continue_until_media_end": False,
                            }
                        ),
                    },
                    {
                        "id": 2,
                        "title": "Make It Yours",
                        "intro_video": "",
                        "target_phrase": "Me llamo Ana.",
                        "translation_hint": "My name is Ana.",
                        "slow_audio": "",
                        "activity_link": None,
                        "step_timing": json.dumps(
                            {
                                "audio_delay_ms": 0,
                                "reveal_text_at_ms": 0,
                                "auto_advance_ms": 0,
                                "lock_continue_until_media_end": False,
                            }
                        ),
                    },
                ],
            )

        if catalog_is_empty and connection.execute(
            select(travel.c.id).limit(1)
        ).first() is None:
            connection.execute(
                insert(travel),
                [
                    {
                        "id": 1,
                        "section_title": "A Table for Two",
                        "scene_image": "https://images.unsplash.com/photo-1559339352-11d035aa65de?auto=format&fit=crop&w=1200&q=80",
                        "target_phrase": "Un café con leche, por favor.",
                        "audio_example": "https://www.soundhelix.com/examples/mp3/SoundHelix-Song-2.mp3",
                        "transcript_hint": "A coffee with milk, please.",
                        "activity_link": None,
                        "step_timing": json.dumps(
                            {
                                "audio_delay_ms": 250,
                                "reveal_text_at_ms": 700,
                                "auto_advance_ms": 0,
                                "lock_continue_until_media_end": True,
                            }
                        ),
                    },
                    {
                        "id": 2,
                        "section_title": "Ask a Question",
                        "scene_image": "https://images.unsplash.com/photo-1517248135467-4c7edcad34c4?auto=format&fit=crop&w=1200&q=80",
                        "target_phrase": "¿Qué me recomienda?",
                        "audio_example": "",
                        "transcript_hint": "What do you recommend?",
                        "activity_link": None,
                        "step_timing": json.dumps(
                            {
                                "audio_delay_ms": 0,
                                "reveal_text_at_ms": 500,
                                "auto_advance_ms": 0,
                                "lock_continue_until_media_end": False,
                            }
                        ),
                    },
                ],
            )

    _ensure_activity_link_columns(engine)
    _make_disclosure_lessons_independent(engine)
    initialize_world_database(engine)
    return engine


if __name__ == "__main__":
    initialize_database()
    print(f"Initialized lesson database at {DEFAULT_DATABASE_PATH}")
