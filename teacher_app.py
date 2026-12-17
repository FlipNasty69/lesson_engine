from __future__ import annotations

import hmac
import os
import secrets
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, abort, redirect, render_template, request, session, url_for

from integrations.supabase import SupabaseError, teacher_data

load_dotenv(Path.home() / ".lesson_engine.env")


def create_teacher_app() -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("TEACHER_FLASK_SECRET_KEY") or secrets.token_hex(32),
        TEACHER_DASHBOARD_PASSWORD=os.environ.get("TEACHER_DASHBOARD_PASSWORD", ""),
        SUPABASE_URL=os.environ.get("SUPABASE_URL"),
        SUPABASE_SECRET_KEY=os.environ.get("SUPABASE_SECRET_KEY"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
    )

    @app.before_request
    def restrict_to_laptop():
        if request.remote_addr not in {"127.0.0.1", "::1", "localhost"}:
            abort(404)
        if request.endpoint not in {"login", "login_submit"} and not session.get(
            "teacher_authenticated"
        ):
            return redirect(url_for("login"))

    @app.get("/login")
    def login():
        return render_template("teacher_login.html")

    @app.post("/login")
    def login_submit():
        expected = app.config["TEACHER_DASHBOARD_PASSWORD"]
        supplied = request.form.get("password", "")
        if expected and hmac.compare_digest(supplied, expected):
            session.clear()
            session["teacher_authenticated"] = True
            return redirect(url_for("dashboard"))
        return render_template("teacher_login.html", error="Incorrect password."), 401

    @app.get("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.get("/")
    def dashboard():
        if not app.config["TEACHER_DASHBOARD_PASSWORD"]:
            return (
                "Set TEACHER_DASHBOARD_PASSWORD before starting the private teacher dashboard.",
                503,
            )
        try:
            progress_rows, users = teacher_data()
        except SupabaseError:
            app.logger.exception("Could not load teacher data from Supabase")
            return (
                render_template(
                    "teacher_dashboard.html",
                    error="Could not load Supabase data. Check the local app configuration and connection.",
                    students=[],
                    progress_rows=[],
                ),
                503,
            )
        user_by_id = {user["id"]: user for user in users if user.get("id")}
        students = {}
        for row in progress_rows:
            student_id = row["user_id"]
            user = user_by_id.get(student_id, {})
            student = students.setdefault(
                student_id,
                {
                    "user_id": student_id,
                    "email": user.get("email", ""),
                    "display_name": (user.get("user_metadata") or {}).get(
                        "display_name", ""
                    ),
                    "lessons_completed": 0,
                    "xp": 0,
                    "last_updated": row.get("updated_at"),
                },
            )
            student["lessons_completed"] += int(bool(row.get("completed")))
            student["xp"] += int(row.get("xp") or 0)
            if row.get("updated_at") and (
                not student["last_updated"]
                or row["updated_at"] > student["last_updated"]
            ):
                student["last_updated"] = row["updated_at"]
        for user in users:
            user_id = user.get("id")
            if user_id and user_id not in students:
                students[user_id] = {
                    "user_id": user_id,
                    "email": user.get("email", ""),
                    "display_name": (user.get("user_metadata") or {}).get(
                        "display_name", ""
                    ),
                    "lessons_completed": 0,
                    "xp": 0,
                    "last_updated": None,
                }
        return render_template(
            "teacher_dashboard.html",
            students=sorted(
                students.values(), key=lambda student: (student["email"].lower())
            ),
            progress_rows=progress_rows,
            error=None,
        )

    return app


app = create_teacher_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5001, debug=False)
