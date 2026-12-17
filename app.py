from __future__ import annotations

import os
import secrets
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, g, jsonify, redirect, render_template, request, session, url_for

from blueprints.auth import (
    auth_bp,
    initialize_auth_storage,
    load_auth_session,
    remove_auth_session,
)
from blueprints.calls import calls_bp
from blueprints.dashboard import dashboard_bp
from blueprints.lesson import lesson_bp
from blueprints.world import world_bp
from database.init_db import DEFAULT_DATABASE_PATH, initialize_database
from integrations.supabase import SupabaseError

load_dotenv(Path.home() / ".lesson_engine.env")


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32),
        DATABASE_PATH=str(DEFAULT_DATABASE_PATH),
        ADMIN_EMAIL=os.environ.get("ADMIN_EMAIL", "").strip().lower(),
        ADMIN_PASSWORD=os.environ.get("ADMIN_PASSWORD", ""),
        WORLD_EDITOR_PASSWORD=os.environ.get("WORLD_EDITOR_PASSWORD"),
        WORLD_EDITOR_ADMIN_EMAIL=os.environ.get(
            "WORLD_EDITOR_ADMIN_EMAIL", ""
        ).strip().lower(),
        SUPABASE_URL=os.environ.get("SUPABASE_URL"),
        SUPABASE_PUBLISHABLE_KEY=os.environ.get("SUPABASE_PUBLISHABLE_KEY")
        or os.environ.get("SUPABASE_ANON_KEY"),
        AUTH_SESSION_DATABASE_PATH=os.environ.get("AUTH_SESSION_DATABASE_PATH")
        or str(Path.home() / ".lesson_engine" / "auth_sessions.sqlite3"),
        TEST_LOGIN_ENABLED=os.environ.get("TEST_LOGIN_ENABLED", "").lower() == "true",
        TEST_LOGIN_PASSWORD=os.environ.get("TEST_LOGIN_PASSWORD"),
        AUTH_REQUIRED=not bool(test_config and test_config.get("TESTING")),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "").lower() == "true",
    )
    if test_config:
        app.config.update(test_config)
        if "AUTH_SESSION_DATABASE_PATH" not in test_config:
            app.config["AUTH_SESSION_DATABASE_PATH"] = (
                app.config["DATABASE_PATH"] + ".auth.sqlite3"
            )

    app.extensions["lesson_engine"] = initialize_database(app.config["DATABASE_PATH"])
    app.extensions["auth_session_engine"] = initialize_auth_storage(
        app.config["AUTH_SESSION_DATABASE_PATH"]
    )

    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(calls_bp)
    app.register_blueprint(lesson_bp)
    app.register_blueprint(world_bp)

    for blueprint_name in ("games", "quizzes", "speaking", "vocabulary"):
        mock_blueprint = _make_mock_blueprint(blueprint_name)
        app.register_blueprint(mock_blueprint, url_prefix="/" + blueprint_name)

    @app.before_request
    def authenticate_request():
        if not app.config["AUTH_REQUIRED"]:
            import uuid

            session.setdefault("user_id", uuid.uuid4().hex)
            g.user_id = session["user_id"]
            g.student_name = "Student"
            g.access_token = None
            g.is_test_mode = False
            g.is_admin = False
            return None
        if request.endpoint == "static" or (
            request.endpoint
            and request.endpoint.startswith(("auth.", "world."))
        ):
            return None
        admin_email = app.config.get("ADMIN_EMAIL", "").strip().lower()
        signed_in_admin = session.get("admin_email", "")
        if (
            admin_email
            and app.config.get("ADMIN_PASSWORD")
            and signed_in_admin
            and secrets.compare_digest(
                signed_in_admin, admin_email
            )
        ):
            g.user_id = "admin-preview"
            g.student_name = "Administrator"
            g.student_email = admin_email
            g.access_token = None
            g.is_test_mode = True
            g.is_admin = True
            return None
        if signed_in_admin:
            session.clear()
        if session.get("test_mode"):
            if app.config.get("TEST_LOGIN_ENABLED") and request.remote_addr in {
                "127.0.0.1",
                "::1",
                "localhost",
            }:
                g.user_id = "non-tracking-test-user"
                g.student_name = "Test Student"
                g.access_token = None
                g.is_test_mode = True
                g.is_admin = False
                return None
            session.clear()
        handle = session.get("auth_session_id")
        if handle:
            try:
                auth_session = load_auth_session(handle)
            except SupabaseError:
                app.logger.exception("Could not refresh the signed-in Supabase session")
                remove_auth_session(handle)
                auth_session = None
            if auth_session:
                g.user_id = auth_session["user_id"]
                g.access_token = auth_session["access_token"]
                g.is_test_mode = False
                g.is_admin = False
                g.student_email = auth_session["email"]
                g.student_name = (
                    auth_session.get("display_name")
                    or auth_session["email"].partition("@")[0]
                )
                return None
            session.clear()
        if request.path.startswith("/api/"):
            return jsonify(error="Please log in to continue."), 401
        return redirect(url_for("auth.login", next=request.full_path))

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("404.html"), 404

    @app.errorhandler(SupabaseError)
    def supabase_unavailable(error):
        app.logger.error("Supabase request failed: %s", error)
        if request.path.startswith("/api/"):
            return jsonify(error="Progress service is temporarily unavailable."), 503
        return (
            render_template(
                "service_error.html",
                message="The account or progress service is temporarily unavailable. Please try again.",
            ),
            503,
        )

    return app


def _make_mock_blueprint(name: str):
    from flask import Blueprint
    from flask import request

    blueprint = Blueprint(name, __name__)

    def placeholder(activity: str | None = None):
        return render_template(
            "placeholder.html",
            app_name=name.replace("_", " ").title(),
            dashboard_url=url_for("dashboard.index"),
            lesson_table=request.args.get("lesson_table"),
            row_id=request.args.get("row_id"),
            progress_api_url=url_for("dashboard.progress_api"),
        )

    blueprint.add_url_rule("/", endpoint="index", view_func=placeholder)
    blueprint.add_url_rule("/<path:activity>", endpoint="activity", view_func=placeholder)
    return blueprint


app = create_app()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG", "").lower() == "true",
    )
