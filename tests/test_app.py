import json
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta
from unittest.mock import patch

from sqlalchemy import (
    Column,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    insert,
    select,
    update,
)

from app import create_app
from blueprints.lesson import _audio_sources
from database.init_db import _normalize_module_one_ask_steps
from database.world import WORLD_ROOT_ID
from integrations.google_calendar import MONTERREY


class ModuleOneRecordingFlowTests(unittest.TestCase):
    def test_final_nickname_ask_moves_after_instruction_and_remains_answer_gated(self):
        rows = [
            {
                "id": 24,
                "section_title": "ask nickname",
                "test_check_audio": "nickname-question.opus",
                "test_check_en": "Do you have a nickname?",
                "test_check_feliponetica": "du yu jav ei nikneim",
                "recoding_button": "true",
            },
            {
                "id": 25,
                "section_title": "checkpoint",
                "explanation_es": "Lo dijiste bien?",
                "yes_no_buttons": "false = return to slide id 18",
            },
        ]

        _normalize_module_one_ask_steps(rows)
        instruction, ask = rows

        self.assertEqual(instruction["section_title"], "instruction")
        self.assertEqual(
            instruction["explanation_es"], "Y ahora tú pregunta por el apodo"
        )
        self.assertIsNone(instruction["recoding_button"])
        self.assertEqual(ask["section_title"], "ask nickname")
        self.assertEqual(ask["recoding_button"], "true")
        self.assertIsNone(ask["prompt_audio"])
        self.assertEqual(ask["test_check_audio"], "nickname-question.opus")
        self.assertEqual(ask["test_check_en"], "Do you have a nickname?")
        self.assertIsNone(ask["yes_no_buttons"])

    def test_final_nickname_ask_is_repaired_when_workbook_title_was_already_changed(self):
        rows = [
            {
                "id": 24,
                "section_title": "ask nickname",
                "test_check_audio": "nickname-question.opus",
                "test_check_en": "Do you have a nickname?",
            },
            {
                "id": 25,
                "section_title": "ask nickname",
                "explanation_es": "Lo dijiste bien?",
            },
        ]

        _normalize_module_one_ask_steps(rows)

        instruction, ask = rows
        self.assertEqual(instruction["section_title"], "instruction")
        self.assertEqual(ask["section_title"], "ask nickname")
        self.assertEqual(ask["recoding_button"], "true")
        self.assertEqual(ask["test_check_audio"], "nickname-question.opus")
        self.assertEqual(ask["test_check_en"], "Do you have a nickname?")
        self.assertIsNone(ask["yes_no_buttons"])


def _module_one_test_rows():
    return [
        {
            "id": row_id,
            "section_title": f"Test step {row_id}",
            "yes_no_buttons": "true" if row_id == 5 else None,
            "recoding_button": "true" if row_id == 4 else None,
        }
        for row_id in range(1, 17)
    ]


def _create_app_with_module_one_rows(config, rows):
    app = create_app(config)
    engine = app.extensions["lesson_engine"]
    module_one = Table("lesson_1", MetaData(), autoload_with=engine)
    with engine.begin() as connection:
        for row in rows:
            values = {name: value for name, value in row.items() if name != "id"}
            result = connection.execute(
                update(module_one)
                .where(module_one.c.id == row["id"])
                .values(**values)
            )
            if not result.rowcount:
                connection.execute(insert(module_one).values(**row))
    return app


class LessonMediaTests(unittest.TestCase):
    def test_sqlite_audio_survives_restart_and_returns_as_separate_lesson_blocks(self):
        temp_dir = tempfile.TemporaryDirectory()
        database_path = str(Path(temp_dir.name) / "test.sqlite3")
        audio_urls = "https://example.test/one.opus\nhttps://example.test/two.opus"
        app_config = {
            "TESTING": True,
            "SECRET_KEY": "test-key",
            "DATABASE_PATH": database_path,
        }
        initial_app = _create_app_with_module_one_rows(
            app_config, [{"id": 1, "section_title": "initial"}]
        )
        initial_app.extensions["lesson_engine"].dispose()
        initial_app.extensions["auth_session_engine"].dispose()

        app = _create_app_with_module_one_rows(
            app_config,
            [
                {"id": 1, "section_title": "refreshed"},
                {
                    "id": 20,
                    "section_title": "audio recording test",
                    "test_check_audio": audio_urls,
                    "recoding_button": "true",
                },
            ],
        )
        try:
            response = app.test_client().get("/api/lesson/lesson_1")
            self.assertEqual(response.status_code, 200)
            lesson_row = next(
                row for row in response.get_json()["rows"] if row["row_id"] == 20
            )
            audio_blocks = [
                block
                for block in lesson_row["blocks"]
                if block["column"] == "test_check_audio"
            ]
            self.assertEqual(
                [block["value"] for block in audio_blocks],
                ["https://example.test/one.opus", "https://example.test/two.opus"],
            )
            self.assertEqual(
                _audio_sources(
                    "https://example.test/one.opus, https://example.test/two.opus"
                ),
                ["https://example.test/one.opus", "https://example.test/two.opus"],
            )
            self.assertEqual(
                _audio_sources(
                    "https://example.test/one.opus | https://example.test/two.opus"
                ),
                ["https://example.test/one.opus", "https://example.test/two.opus"],
            )
            self.assertEqual(
                _audio_sources(
                    '["https://example.test/one.opus","https://example.test/two.opus"]'
                ),
                ["https://example.test/one.opus", "https://example.test/two.opus"],
            )
        finally:
            app.extensions["lesson_engine"].dispose()
            app.extensions["auth_session_engine"].dispose()
            temp_dir.cleanup()


class LessonDashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        database_path = str(Path(self.temp_dir.name) / "test.sqlite3")
        self.app = _create_app_with_module_one_rows(
            {
                "TESTING": True,
                "SECRET_KEY": "test-key",
                "DATABASE_PATH": database_path,
                "WORLD_EDITOR_ADMIN_EMAIL": "admin@example.test",
                "WORLD_EDITOR_PASSWORD": "editor-test-password",
            },
            _module_one_test_rows(),
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.app.extensions["lesson_engine"].dispose()
        self.app.extensions["auth_session_engine"].dispose()
        self.temp_dir.cleanup()

    def _world_editor_headers(self):
        login = self.client.post(
            "/world/editor/login",
            data={
                "email": "admin@example.test",
                "password": "editor-test-password",
            },
        )
        self.assertEqual(login.status_code, 302)
        self.client.get("/world/editor")
        with self.client.session_transaction() as browser_session:
            return {"X-CSRF-Token": browser_session["world_editor_csrf"]}

    def test_instruction_slide_does_not_invent_audio(self):
        response = self.client.get("/api/lesson/lesson_1")
        self.assertEqual(response.status_code, 200)
        first_slide = next(
            row for row in response.get_json()["rows"] if row["row_id"] == 1
        )
        self.assertFalse(
            any(block["role"] == "audio" for block in first_slide["blocks"])
        )

    def test_city_of_cities_seeds_blueprint_hierarchy_and_placeholders(self):
        from sqlalchemy import MetaData, Table, func

        response = self.client.get("/world/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'href="/"', response.data)
        self.assertIn(b"Admin login", response.data)
        self.assertNotIn(b"Structural editor", response.data)
        self.assertIn(b"Noun City", response.data)
        self.assertIn(b"Adjective City", response.data)
        self.assertIn(b"Verb City", response.data)
        self.assertIn(b"Determiner City", response.data)
        self.assertIn(b"Discourse Markers City", response.data)
        self.assertNotIn(b"Pronoun City", response.data)

        nodes = Table(
            "world_nodes",
            MetaData(),
            autoload_with=self.app.extensions["lesson_engine"],
        )
        with self.app.extensions["lesson_engine"].connect() as connection:
            counts = {
                kind: connection.execute(
                    select(func.count()).select_from(nodes).where(nodes.c.type == kind)
                ).scalar_one()
                for kind in ("city", "district", "building", "department", "lesson")
            }
            verb_districts = connection.execute(
                select(func.count())
                .select_from(nodes)
                .where(
                    nodes.c.type == "district",
                    nodes.c.parent_id == "city:verb",
                )
            ).scalar_one()
        self.assertEqual(counts["city"], 5)
        self.assertEqual(counts["district"], 49)
        self.assertEqual(counts["building"], 142)
        self.assertEqual(counts["lesson"], 2119)
        self.assertEqual(verb_districts, 16)

        placeholder = self.client.get("/world/noun:lesson:01:01:001")
        self.assertEqual(placeholder.status_code, 200)
        self.assertIn(b"LESSON PLACEHOLDER", placeholder.data)
        self.assertIn(b"NOT POPULATED", placeholder.data)
        self.assertIn(b"No activity or external page is launched", placeholder.data)

    def test_world_editor_adds_moves_renames_and_persists_locations(self):
        headers = self._world_editor_headers()
        created = self.client.post(
            "/api/world/nodes",
            json={
                "type": "city",
                "parent_id": WORLD_ROOT_ID,
                "name": "Editor Test City",
            },
            headers=headers,
        )
        self.assertEqual(created.status_code, 201)
        new_city_id = created.get_json()["id"]

        district_id = "noun:district:01"
        moved = self.client.patch(
            f"/api/world/nodes/{district_id}",
            json={
                "name": "Renamed Naming District",
                "parent_id": new_city_id,
                "order_index": 0,
            },
            headers=headers,
        )
        self.assertEqual(moved.status_code, 200)

        tree = self.client.get("/api/world/tree").get_json()["tree"]
        added_city = next(child for child in tree["children"] if child["id"] == new_city_id)
        self.assertEqual(added_city["children"][0]["name"], "Renamed Naming District")
        self.assertEqual(added_city["children"][0]["id"], district_id)

        database_path = str(Path(self.temp_dir.name) / "test.sqlite3")
        restarted_app = _create_app_with_module_one_rows(
            {
                "TESTING": True,
                "SECRET_KEY": "test-key",
                "DATABASE_PATH": database_path,
                "WORLD_EDITOR_ADMIN_EMAIL": "admin@example.test",
                "WORLD_EDITOR_PASSWORD": "editor-test-password",
            },
            _module_one_test_rows(),
        )
        try:
            restarted_client = restarted_app.test_client()
            restarted_client.post(
                "/world/editor/login",
                data={
                    "email": "admin@example.test",
                    "password": "editor-test-password",
                },
            )
            persisted_tree = restarted_client.get("/api/world/tree").get_json()["tree"]
            persisted_city = next(
                child
                for child in persisted_tree["children"]
                if child["id"] == new_city_id
            )
            self.assertEqual(persisted_city["children"][0]["name"], "Renamed Naming District")
        finally:
            restarted_app.extensions["lesson_engine"].dispose()
            restarted_app.extensions["auth_session_engine"].dispose()

    def test_world_integrations_are_configurable_without_student_launch_links(self):
        headers = self._world_editor_headers()
        lesson_id = "noun:lesson:01:01:001"
        response = self.client.post(
            f"/api/world/nodes/{lesson_id}/applications",
            json={
                "name": "Vocabulary game",
                "application_type": "game",
                "destination": "https://example.test/game",
                "integration_method": "new_tab",
                "display_label": "Open game",
                "active": True,
            },
            headers=headers,
        )
        self.assertEqual(response.status_code, 201)
        application_id = response.get_json()["id"]
        configured_destination = self.client.patch(
            f"/api/world/nodes/{lesson_id}",
            json={
                "destination_type": "external",
                "destination_url": "https://example.test/primary",
            },
            headers=headers,
        )
        self.assertEqual(configured_destination.status_code, 200)
        updated = self.client.patch(
            f"/api/world/applications/{application_id}",
            json={
                "destination": "/games/vocab-match",
                "display_label": "Play later",
                "active": False,
            },
            headers=headers,
        )
        self.assertEqual(updated.status_code, 200)
        placeholder = self.client.get(f"/world/{lesson_id}")
        self.assertEqual(placeholder.status_code, 200)
        self.assertIn(b"Vocabulary game", placeholder.data)
        self.assertIn(b"does not launch them", placeholder.data)
        self.assertNotIn(b'href="https://example.test/game"', placeholder.data)
        self.assertNotIn(b'href="https://example.test/primary"', placeholder.data)
        self.assertIn(b"Inactive", placeholder.data)

        internal = self.client.post(
            "/api/world/nodes",
            json={
                "type": "lesson",
                "parent_id": "noun:department:01:01:01",
                "name": "Foundations Shortcut",
                "status": "ACTIVE",
                "destination_type": "internal",
                "destination_url": "/lessons/lesson_foundations",
            },
            headers=headers,
        )
        self.assertEqual(internal.status_code, 201)
        internal_id = internal.get_json()["id"]
        dashboard = self.client.get("/")
        self.assertIn(b"Choose any lesson", dashboard.data)
        self.assertIn(b"Foundations Shortcut", dashboard.data)
        opened = self.client.get(f"/world/{internal_id}")
        self.assertEqual(opened.status_code, 302)
        self.assertEqual(opened.headers["Location"], "/lessons/lesson_foundations")

        disconnected = self.client.delete(
            f"/api/world/applications/{application_id}",
            json={"confirm": True},
            headers=headers,
        )
        self.assertEqual(disconnected.status_code, 200)
        self.assertNotIn(b"Vocabulary game", self.client.get(f"/world/{lesson_id}").data)

    def test_world_editor_requires_typed_confirmation_for_large_deletions(self):
        headers = self._world_editor_headers()
        unsafe = self.client.delete(
            "/api/world/nodes/city:noun",
            json={"confirm": True},
            headers=headers,
        )
        self.assertEqual(unsafe.status_code, 409)
        self.assertTrue(unsafe.get_json()["requires_name"])

        safe = self.client.delete(
            "/api/world/nodes/city:noun",
            json={"confirm": True, "confirm_name": "Noun City"},
            headers=headers,
        )
        self.assertEqual(safe.status_code, 200)
        self.assertGreater(safe.get_json()["deleted"], 100)

    def test_world_export_import_and_undo_restore_a_valid_hierarchy(self):
        headers = self._world_editor_headers()
        exported = self.client.get("/api/world/export")
        self.assertEqual(exported.status_code, 200)
        payload = json.loads(exported.data)
        noun_city = next(node for node in payload["nodes"] if node["id"] == "city:noun")
        noun_city["name"] = "Restored Noun City"

        imported = self.client.post(
            "/api/world/import",
            json=payload,
            headers=headers,
        )
        self.assertEqual(imported.status_code, 200)
        tree = self.client.get("/api/world/tree").get_json()["tree"]
        self.assertIn("Restored Noun City", [node["name"] for node in tree["children"]])

        undone = self.client.post("/api/world/undo", json={}, headers=headers)
        self.assertEqual(undone.status_code, 200)
        restored_tree = self.client.get("/api/world/tree").get_json()["tree"]
        self.assertIn("Noun City", [node["name"] for node in restored_tree["children"]])
        self.assertNotIn(
            "Restored Noun City",
            [node["name"] for node in restored_tree["children"]],
        )

        payload["nodes"].append(dict(payload["nodes"][0]))
        invalid = self.client.post(
            "/api/world/import",
            json=payload,
            headers=headers,
        )
        self.assertEqual(invalid.status_code, 400)

    def test_remote_world_editor_requires_password_and_csrf_token(self):
        database_path = str(Path(self.temp_dir.name) / "remote-world.sqlite3")
        remote_app = _create_app_with_module_one_rows(
            {
                "TESTING": True,
                "SECRET_KEY": "test-key",
                "DATABASE_PATH": database_path,
                "WORLD_EDITOR_ADMIN_EMAIL": "admin@example.test",
                "WORLD_EDITOR_PASSWORD": "owner-password",
            },
            _module_one_test_rows(),
        )
        remote_app.config["AUTH_REQUIRED"] = True
        try:
            remote_client = remote_app.test_client()
            remote = {"REMOTE_ADDR": "192.0.2.10"}
            login_page = remote_client.get(
                "/world/editor/login", environ_base=remote
            )
            self.assertEqual(login_page.status_code, 200)
            self.assertIn(b"Admin email", login_page.data)
            restricted = remote_client.get("/world/editor", environ_base=remote)
            self.assertEqual(restricted.status_code, 302)
            self.assertIn("/world/editor/login", restricted.headers["Location"])
            wrong_email = remote_client.post(
                "/world/editor/login",
                data={"email": "other@example.test", "password": "owner-password"},
                environ_base=remote,
            )
            self.assertEqual(wrong_email.status_code, 401)
            login = remote_client.post(
                "/world/editor/login",
                data={
                    "email": "admin@example.test",
                    "password": "owner-password",
                },
                environ_base=remote,
            )
            self.assertEqual(login.status_code, 302)
            editor = remote_client.get("/world/editor", environ_base=remote)
            self.assertEqual(editor.status_code, 200)

            with remote_client.session_transaction() as browser_session:
                token = browser_session["world_editor_csrf"]
            payload = {
                "type": "city",
                "parent_id": WORLD_ROOT_ID,
                "name": "Remote Editor City",
            }
            missing_token = remote_client.post(
                "/api/world/nodes",
                json=payload,
                environ_base=remote,
            )
            self.assertEqual(missing_token.status_code, 403)
            created = remote_client.post(
                "/api/world/nodes",
                json=payload,
                headers={"X-CSRF-Token": token},
                environ_base=remote,
            )
            self.assertEqual(created.status_code, 201)
        finally:
            remote_app.extensions["lesson_engine"].dispose()
            remote_app.extensions["auth_session_engine"].dispose()

    def test_dashboard_and_two_dynamic_lesson_shapes(self):
        dashboard = self.client.get("/")
        self.assertEqual(dashboard.status_code, 200)
        self.assertNotIn(b"First Conversations", dashboard.data)
        self.assertNotIn(b"Travel Essentials &amp; Directions", dashboard.data)
        for number in range(1, 6):
            self.assertIn(f"Lesson {number}".encode(), dashboard.data)
        self.assertIn(b'href="/lessons/lesson_1"', dashboard.data)
        module_one = self.client.get("/api/lesson/lesson_1").get_json()
        self.assertEqual(len(module_one["rows"]), 16)
        self.assertIn(
            ("yes_no_buttons", "interaction"),
            [
                (block["column"], block["role"])
                for block in module_one["rows"][4]["blocks"]
            ],
        )
        self.assertIn(
            ("recoding_button", "interaction"),
            [
                (block["column"], block["role"])
                for block in module_one["rows"][3]["blocks"]
            ],
        )
        player = self.client.get("/lessons/lesson_foundations")
        self.assertEqual(player.status_code, 404)
        module_player = self.client.get("/lessons/lesson_1")
        self.assertEqual(module_player.status_code, 200)
        self.assertIn(b"lesson_player.js", module_player.data)
        lesson_js = self.client.get("/static/js/lesson_player.js")
        self.assertIn(b"lesson_player_text_group", lesson_js.data)
        self.assertIn(b"lesson_player_audio_pill", lesson_js.data)
        lesson_html = self.client.get("/lessons/lesson_1")
        self.assertNotIn(b'lesson_player_replay', lesson_html.data)
        lesson_css = self.client.get("/static/css/lesson_player.css")
        self.assertIn(b"lesson_player_audio_pill", lesson_css.data)
        self.assertIn(b"lesson_player_continue", lesson_css.data)
        self.assertEqual(self.client.get("/lessons/lesson_travel").status_code, 404)

        for row_id in range(1, 17):
            completed = self.client.post(
                "/api/progress",
                json={
                    "lesson_table": "lesson_1",
                    "row_id": row_id,
                    "completed": True,
                },
            )
            self.assertEqual(completed.status_code, 200)
        self.assertTrue(self.client.get("/api/calls/status").get_json()["can_book_call"])

        foundations = self.client.get("/api/lesson/lesson_foundations").get_json()
        for row_id in (1, 2):
            completed = self.client.post(
                "/api/progress",
                json={
                    "lesson_table": "lesson_foundations",
                    "row_id": row_id,
                    "completed": True,
                },
            )
            self.assertEqual(completed.status_code, 200)
        travel = self.client.get("/api/lesson/lesson_travel").get_json()
        self.assertEqual(len(foundations["rows"]), 2)
        self.assertEqual(len(travel["rows"]), 2)
        self.assertIn(
            "video",
            {block["role"] for block in foundations["rows"][0]["blocks"]},
        )
        self.assertIn(
            "image",
            {block["role"] for block in travel["rows"][0]["blocks"]},
        )
        self.assertEqual(
            foundations["rows"][0]["timing_instructions"]["audio_delay_ms"], 400
        )
        self.assertEqual(self.client.get("/lessons/lesson_travel").status_code, 200)

    def test_registered_course_table_can_be_added_to_progression(self):
        engine = self.app.extensions["lesson_engine"]
        catalog = Table("lessons_catalog", MetaData(), autoload_with=engine)
        new_table = Table(
            "lesson_1_2",
            MetaData(),
            Column("id", Integer, primary_key=True),
            Column("section_title", String(160)),
        )
        new_table.create(engine)
        with engine.begin() as connection:
            connection.execute(
                insert(catalog).values(
                    table_name="lesson_1_2",
                    title="From Another Country",
                    description="Learn to say where you are from.",
                    order_index=3,
                    lesson_type="course",
                    show_on_progression=True,
                )
            )
            connection.execute(
                insert(catalog).values(
                    table_name="lesson_hidden",
                    title="Hidden Lesson",
                    description="Not assigned to a dashboard destination.",
                    order_index=4,
                    lesson_type="course",
                    show_on_progression=False,
                )
            )

        dashboard = self.client.get("/")
        self.assertIn(b"Lesson 2 \xc2\xb7 From Another Country", dashboard.data)
        self.assertIn(b"Complete previous lessons first", dashboard.data)
        self.assertNotIn(b"Hidden Lesson", dashboard.data)

    def test_registered_independent_table_can_be_added_to_city(self):
        engine = self.app.extensions["lesson_engine"]
        catalog = Table("lessons_catalog", MetaData(), autoload_with=engine)
        city_table = Table(
            "lesson_city_one",
            MetaData(),
            Column("id", Integer, primary_key=True),
        )
        city_table.create(engine)
        with engine.begin() as connection:
            connection.execute(
                insert(catalog).values(
                    table_name="lesson_city_one",
                    title="City Lesson",
                    description="An independent lesson in the city.",
                    order_index=3,
                    lesson_type="independent",
                    show_on_progression=False,
                )
            )

        created = self.client.post(
            "/api/world/nodes",
            json={
                "type": "lesson",
                "parent_id": "noun:department:01:01:01",
                "name": "City Lesson",
                "status": "ACTIVE",
                "destination_type": "internal",
                "destination_url": "/lessons/lesson_city_one",
            },
            headers=self._world_editor_headers(),
        )
        self.assertEqual(created.status_code, 201)
        opened = self.client.get(f"/world/{created.get_json()['id']}")
        self.assertEqual(opened.status_code, 302)
        self.assertEqual(opened.headers["Location"], "/lessons/lesson_city_one")

    def test_existing_catalog_is_preserved_instead_of_seeding_demo_lessons(self):
        database_path = Path(self.temp_dir.name) / "existing.sqlite3"
        engine = create_engine("sqlite:///" + str(database_path).replace("\\", "/"))
        metadata = MetaData()
        catalog = Table(
            "lessons_catalog",
            metadata,
            Column("table_name", String(80), primary_key=True),
            Column("title", String(160), nullable=False),
            Column("description", String, nullable=False),
            Column("order_index", Integer, nullable=False, unique=True),
        )
        lesson_one = Table(
            "lesson_custom_one",
            metadata,
            Column("id", Integer, primary_key=True),
            Column("title", String(160), nullable=False),
            Column("target_phrase", Text, nullable=True),
            Column("feliponetica", Text, nullable=True),
            Column("spanish_text", Text, nullable=True),
            Column("prompt_audio", String(500), nullable=True),
            Column("prompt_en", Text, nullable=True),
            Column("prompt_feliponetica", Text, nullable=True),
            Column("prompt_es", Text, nullable=True),
        )
        lesson_two = Table(
            "lesson_custom_two",
            metadata,
            Column("id", Integer, primary_key=True),
            Column("title", String(160), nullable=False),
        )
        metadata.create_all(engine)
        with engine.begin() as connection:
            connection.execute(
                insert(catalog),
                [
                    {
                        "table_name": "lesson_custom_one",
                        "title": "Custom Lesson One",
                        "description": "An existing lesson.",
                        "order_index": 1,
                    },
                    {
                        "table_name": "lesson_custom_two",
                        "title": "Custom Lesson Two",
                        "description": "Another existing lesson.",
                        "order_index": 2,
                    },
                ],
            )
            connection.execute(
                insert(lesson_one),
                [
                    {
                        "id": 1,
                        "title": "A custom step",
                        "target_phrase": "Good <mark>morning</mark>.",
                        "feliponetica": "gud mor-ning.",
                        "spanish_text": "Buenos días.",
                        "prompt_audio": "/static/audio/prompt.opus",
                        "prompt_en": "Where are you going?",
                        "prompt_feliponetica": "wer ar yu gou-ing?",
                        "prompt_es": "¿A dónde vas?",
                    },
                    {
                        "id": 2,
                        "title": "Another custom step",
                        "target_phrase": "I am going home.",
                        "feliponetica": "ai am gou-ing joum.",
                        "spanish_text": "Voy a casa.",
                        "prompt_audio": "/static/audio/coming.opus",
                        "prompt_en": "Are you coming?",
                        "prompt_feliponetica": "ar yu ka-ming?",
                        "prompt_es": "¿Vienes?",
                    },
                ],
            )
            connection.execute(
                insert(lesson_two), [{"id": 1, "title": "Another custom step"}]
            )
        engine.dispose()

        app = _create_app_with_module_one_rows(
            {
                "TESTING": True,
                "SECRET_KEY": "test-key",
                "DATABASE_PATH": str(database_path),
            },
            _module_one_test_rows(),
        )
        try:
            client = app.test_client()
            dashboard = client.get("/")
            self.assertEqual(dashboard.status_code, 200)
            self.assertIn(b"Lesson 1", dashboard.data)
            self.assertIn(b"Lesson 5", dashboard.data)
            self.assertNotIn(b"Custom Lesson One", dashboard.data)
            self.assertNotIn(b"First Conversations", dashboard.data)

            for row_id in range(1, 17):
                completed = client.post(
                    "/api/progress",
                    json={
                        "lesson_table": "lesson_1",
                        "row_id": row_id,
                        "completed": True,
                    },
                )
                self.assertEqual(completed.status_code, 200)
            lesson = client.get("/api/lesson/lesson_custom_one")
            self.assertEqual(lesson.status_code, 200)
            rows = lesson.get_json()["rows"]
            self.assertEqual(len(rows), 2)
            rendered_blocks = rows[0]["blocks"]
            self.assertIn(
                ("target_phrase", "Good <mark>morning</mark>."),
                [(block["column"], block["value"]) for block in rendered_blocks],
            )
            for column, value in (
                ("feliponetica", "gud mor-ning."),
                ("prompt_audio", "/static/audio/prompt.opus"),
                ("prompt_en", "Where are you going?"),
                ("prompt_feliponetica", "wer ar yu gou-ing?"),
            ):
                self.assertIn(
                    (column, value),
                    [(block["column"], block["value"]) for block in rendered_blocks],
                )
            self.assertIn(
                ("spanish_text", "Buenos días."),
                [(block["column"], block["value"]) for block in rendered_blocks],
            )
            self.assertIn(
                ("prompt_en", "Where are you going?"),
                [(block["column"], block["value"]) for block in rendered_blocks],
            )
            self.assertIn(
                ("prompt_es", "¿A dónde vas?"),
                [(block["column"], block["value"]) for block in rendered_blocks],
            )
            second_row_values = {block["value"] for block in rows[1]["blocks"]}
            self.assertIn("Voy a casa.", second_row_values)
            self.assertIn("¿Vienes?", second_row_values)
            self.assertNotIn("Buenos días.", second_row_values)
            self.assertNotIn("¿A dónde vas?", second_row_values)

            migrated_catalog = Table(
                "lessons_catalog",
                MetaData(),
                autoload_with=app.extensions["lesson_engine"],
            )
            with app.extensions["lesson_engine"].connect() as connection:
                catalog_rows = connection.execute(
                    select(migrated_catalog.c.table_name)
                    .where(migrated_catalog.c.lesson_type == "course")
                    .order_by(migrated_catalog.c.order_index)
                ).scalars().all()
            self.assertEqual(
                catalog_rows, ["lesson_1", "lesson_custom_one", "lesson_custom_two"]
            )
        finally:
            app.extensions["lesson_engine"].dispose()
            app.extensions["auth_session_engine"].dispose()

    def test_progress_completion_is_idempotent_and_tracks_activity_status(self):
        completed = self.client.post(
            "/api/progress",
            json={
                "lesson_table": "lesson_1",
                "row_id": 1,
                "completed": True,
            },
        )
        self.assertEqual(completed.status_code, 200)
        self.assertEqual(completed.get_json()["xp_awarded"], 10)

        duplicate = self.client.post(
            "/api/progress",
            json={
                "lesson_table": "lesson_1",
                "row_id": 1,
                "completed": True,
            },
        )
        self.assertEqual(duplicate.get_json()["xp_awarded"], 0)

        activity = self.client.post(
            "/api/progress",
            json={
                "lesson_table": "lesson_1",
                "row_id": 2,
                "activity_completed": True,
                "score": 95,
            },
        )
        self.assertEqual(activity.status_code, 200)
        saved = self.client.get(
            "/api/progress?lesson_table=lesson_1&row_id=2"
        ).get_json()["progress"]
        self.assertTrue(saved["activity_completed"])
        self.assertEqual(saved["score"], 95)

    def test_one_time_call_booking_stays_locked_and_tracks_later_lessons(self):
        self.assertFalse(self.client.get("/api/calls/status").get_json()["can_book_call"])
        for row_id in range(1, 17):
            completed = self.client.post(
                "/api/progress",
                json={
                    "lesson_table": "lesson_1",
                    "row_id": row_id,
                    "completed": True,
                },
            )
            self.assertEqual(completed.status_code, 200)
        self.assertTrue(self.client.get("/api/calls/status").get_json()["can_book_call"])

        start = (datetime.now(MONTERREY) + timedelta(hours=4)).replace(
            second=0, microsecond=0
        ).isoformat(timespec="seconds")
        with patch(
            "blueprints.calls.google_calendar.available_slots",
            return_value={"slots": [{"start": start}]},
        ), patch(
            "blueprints.calls.google_calendar.create_call_event",
            return_value="calendar-event-1",
        ):
            booked = self.client.post(
                "/api/calls/book",
                json={"start": start, "phone": "+52 81 1234 5678"},
            )
        self.assertEqual(booked.status_code, 201)
        self.assertFalse(booked.get_json()["can_book_call"])
        self.assertTrue(booked.get_json()["has_active_call"])
        self.assertTrue(self.client.get("/api/calls/status").get_json()["has_active_call"])
        self.assertEqual(
            self.client.get("/api/calls/slots").status_code,
            409,
        )

        with patch("blueprints.calls.google_calendar.update_call_event") as update_event:
            for row_id in (1, 2):
                completed = self.client.post(
                    "/api/progress",
                    json={
                        "lesson_table": "lesson_foundations",
                        "row_id": row_id,
                        "completed": True,
                    },
                )
                self.assertEqual(completed.status_code, 200)
        update_event.assert_called_once()
        self.assertEqual(update_event.call_args.args[0], "calendar-event-1")
        self.assertIn(
            "lesson_foundations",
            [lesson["table_name"] for lesson in update_event.call_args.args[3]],
        )

    def test_students_must_log_in_and_test_mode_never_tracks_progress(self):
        self.app.config.update(
            AUTH_REQUIRED=True,
            TEST_LOGIN_ENABLED=True,
            TEST_LOGIN_PASSWORD="private-test-password",
        )
        self.assertEqual(self.client.get("/").status_code, 302)
        self.assertEqual(self.client.get("/api/progress").status_code, 401)

        rejected = self.client.post(
            "/test-login", data={"password": "wrong-password"}
        )
        self.assertEqual(rejected.status_code, 400)
        accepted = self.client.post(
            "/test-login", data={"password": "private-test-password"}
        )
        self.assertEqual(accepted.status_code, 302)

        response = self.client.post(
            "/api/progress",
            json={
                "lesson_table": "lesson_1",
                "row_id": 1,
                "completed": True,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.get_json()["tracked"])
        self.assertEqual(response.get_json()["xp_awarded"], 0)
        self.assertEqual(
            self.client.get("/api/progress").get_json(),
            {"progress": [], "xp": 0, "tracked": False},
        )

        progress = Table(
            "user_progress",
            MetaData(),
            autoload_with=self.app.extensions["lesson_engine"],
        )
        with self.app.extensions["lesson_engine"].connect() as connection:
            row_count = connection.execute(
                select(progress).where(progress.c.user_id == "non-tracking-test-user")
            ).all()
        self.assertEqual(row_count, [])

    def test_configured_admin_can_log_in_without_student_account(self):
        self.app.config.update(
            AUTH_REQUIRED=True,
            ADMIN_EMAIL="owner@example.test",
            ADMIN_PASSWORD="private-admin-password",
        )
        login_page = self.client.get("/login")
        self.assertEqual(login_page.status_code, 200)
        self.assertIn(b"login_mobile_brand", login_page.data)
        self.assertIn(b"Feliponetica", login_page.data)
        self.assertNotIn(b"Lingua", login_page.data)
        self.assertIn(b"credentials configured for this app in Render", login_page.data)

        with patch("blueprints.auth.supabase.sign_in") as sign_in:
            rejected = self.client.post(
                "/login",
                data={
                    "email": "owner@example.test",
                    "password": "incorrect-password",
                },
            )
            self.assertEqual(rejected.status_code, 400)
            sign_in.assert_not_called()

            accepted = self.client.post(
                "/login",
                data={
                    "email": "OWNER@example.test",
                    "password": "private-admin-password",
                },
            )
            self.assertEqual(accepted.status_code, 302)
            sign_in.assert_not_called()

        dashboard = self.client.get("/")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"Administrator preview", dashboard.data)
        self.assertIn(b"Log out", dashboard.data)
        progress = self.client.get("/api/progress")
        self.assertEqual(
            progress.get_json(), {"progress": [], "xp": 0, "tracked": False}
        )
        self.assertEqual(self.client.get("/logout").status_code, 302)
        self.assertEqual(self.client.get("/").status_code, 302)

    def test_student_login_keeps_supabase_tokens_server_side(self):
        self.app.config["AUTH_REQUIRED"] = True
        auth_response = {
            "access_token": "private-access-token",
            "refresh_token": "private-refresh-token",
            "expires_in": 3600,
            "user": {
                "id": "student-uuid",
                "email": "student@example.test",
                "user_metadata": {"display_name": "Student"},
            },
        }
        with patch("blueprints.auth.supabase.sign_in", return_value=auth_response), patch(
            "blueprints.dashboard.supabase.progress_for_user", return_value=[]
        ):
            response = self.client.post(
                "/login",
                data={"email": "student@example.test", "password": "password123"},
            )
            self.assertEqual(response.status_code, 302)
            dashboard = self.client.get("/")
            self.assertEqual(dashboard.status_code, 200)
            progress = self.client.get("/api/progress")
            self.assertEqual(progress.status_code, 200)
            self.assertTrue(progress.get_json()["tracked"])

        with self.client.session_transaction() as browser_session:
            handle = browser_session["auth_session_id"]
            self.assertNotIn("access_token", browser_session)
            self.assertNotIn("refresh_token", browser_session)
        auth_sessions = Table(
            "auth_sessions",
            MetaData(),
            autoload_with=self.app.extensions["auth_session_engine"],
        )
        with self.app.extensions["auth_session_engine"].connect() as connection:
            saved_session = connection.execute(
                select(auth_sessions).where(auth_sessions.c.id == handle)
            ).mappings().one()
        self.assertEqual(saved_session["access_token"], "private-access-token")
        self.assertEqual(saved_session["refresh_token"], "private-refresh-token")

    def test_teacher_dashboard_is_local_and_password_protected(self):
        from teacher_app import create_teacher_app

        teacher_app = create_teacher_app()
        teacher_app.config.update(
            TESTING=True,
            TEACHER_DASHBOARD_PASSWORD="teacher-password",
        )
        client = teacher_app.test_client()
        self.assertEqual(client.get("/").status_code, 302)
        self.assertEqual(
            client.get("/", environ_base={"REMOTE_ADDR": "192.0.2.10"}).status_code,
            404,
        )
        with patch(
            "teacher_app.teacher_data",
            return_value=(
                [
                    {
                        "user_id": "student-uuid",
                        "lesson_table": "lesson_foundations",
                        "row_id": 1,
                        "score": 90,
                        "xp": 10,
                        "completed": True,
                        "activity_completed": False,
                        "completed_at": "2026-12-01T10:00:00Z",
                        "updated_at": "2026-12-01T10:00:00Z",
                    }
                ],
                [
                    {
                        "id": "student-uuid",
                        "email": "student@example.test",
                        "user_metadata": {"display_name": "Student"},
                    }
                ],
            ),
        ):
            self.assertEqual(
                client.post("/login", data={"password": "teacher-password"}).status_code,
                302,
            )
            dashboard = client.get("/")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"student@example.test", dashboard.data)
        self.assertIn(b"lesson_foundations", dashboard.data)

    def test_dashboard_has_no_legacy_grammar_map(self):
        dashboard = self.client.get("/")
        self.assertNotIn(b"Grammar world", dashboard.data)
        self.assertNotIn(b"/grammar/", dashboard.data)
        with self.app.extensions["lesson_engine"].connect() as connection:
            catalog = Table(
                "lessons_catalog",
                MetaData(),
                autoload_with=self.app.extensions["lesson_engine"],
            )
            legacy_count = connection.execute(
                select(catalog.c.table_name).where(
                    catalog.c.lesson_type == "grammar_map"
                )
            ).all()
        self.assertEqual(legacy_count, [])

    def test_unregistered_or_malformed_lesson_is_not_reflected(self):
        self.assertEqual(self.client.get("/api/lesson/not_a_lesson").status_code, 404)
        self.assertEqual(
            self.client.get("/api/lesson/lesson_foundations%3Bdrop").status_code, 404
        )
        response = self.client.post(
            "/api/progress",
            json={"lesson_table": "not_a_lesson", "row_id": 1, "completed": True},
        )
        self.assertEqual(response.status_code, 404)

    def test_external_mock_route_receives_lesson_context(self):
        response = self.client.get(
            "/games/vocab-match?lesson_table=lesson_foundations&row_id=1"
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Complete demo activity", response.data)
        self.assertIn(b"lesson_foundations", response.data)


if __name__ == "__main__":
    unittest.main()
