from __future__ import annotations

import hmac
import re
import secrets
import time
from datetime import datetime
from pathlib import Path

from flask import (
    Blueprint,
    current_app,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from sqlalchemy import (
    Column,
    DateTime,
    MetaData,
    String,
    Table,
    create_engine,
    delete,
    insert,
    select,
    update,
)

from integrations import supabase


auth_bp = Blueprint("auth", __name__)
_metadata = MetaData()
auth_sessions = Table(
    "auth_sessions",
    _metadata,
    Column("id", String(64), primary_key=True),
    Column("user_id", String(64), nullable=False),
    Column("email", String(320), nullable=False),
    Column("display_name", String(160), nullable=False, default=""),
    Column("access_token", String, nullable=False),
    Column("refresh_token", String, nullable=False),
    Column("expires_at", DateTime, nullable=False),
)


def initialize_auth_storage(path: str):
    database_path = Path(path)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        "sqlite:///" + str(database_path).replace("\\", "/"), future=True
    )
    _metadata.create_all(engine)
    return engine


def store_auth_response(auth_response: dict) -> None:
    user = auth_response.get("user") or {}
    user_id = user.get("id")
    if not user_id or not auth_response.get("access_token"):
        raise supabase.SupabaseError(
            "Supabase did not return a signed-in session. Check whether email confirmation is enabled."
        )
    metadata = user.get("user_metadata") or {}
    handle = secrets.token_urlsafe(32)
    record = {
        "id": handle,
        "user_id": user_id,
        "email": user.get("email", ""),
        "display_name": metadata.get("display_name", ""),
        "access_token": auth_response["access_token"],
        "refresh_token": auth_response.get("refresh_token", ""),
        "expires_at": datetime.fromtimestamp(supabase.token_expiry(auth_response)),
    }
    engine = current_app.extensions["auth_session_engine"]
    with engine.begin() as connection:
        connection.execute(insert(auth_sessions).values(**record))
    session.clear()
    session["auth_session_id"] = handle


@auth_bp.get("/login")
def login():
    return render_template(
        "auth_login.html",
        test_login_enabled=(
            current_app.config.get("TEST_LOGIN_ENABLED") and _is_local_request()
        ),
    )


@auth_bp.post("/login")
def login_submit():
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    if not email or not password:
        return render_template("auth_login.html", error="Enter your email and password."), 400
    admin_email = current_app.config.get("ADMIN_EMAIL", "").strip().lower()
    admin_password = current_app.config.get("ADMIN_PASSWORD", "")
    if admin_email and admin_password and hmac.compare_digest(email, admin_email):
        if hmac.compare_digest(password, admin_password):
            session.clear()
            session["admin_email"] = admin_email
            return redirect(url_for("dashboard.index"))
        return render_template(
            "auth_login.html", error="The email or password is incorrect."
        ), 400
    try:
        store_auth_response(supabase.sign_in(email, password))
    except supabase.SupabaseError as error:
        return render_template("auth_login.html", error=str(error)), 400
    return redirect(url_for("dashboard.index"))


@auth_bp.get("/signup")
def signup():
    return render_template("auth_signup.html")


@auth_bp.post("/signup")
def signup_submit():
    display_name = request.form.get("display_name", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return render_template("auth_signup.html", error="Enter a valid email address."), 400
    if len(password) < 8:
        return render_template(
            "auth_signup.html", error="Use a password with at least 8 characters."
        ), 400
    try:
        response = supabase.sign_up(email, password, display_name)
        if response.get("access_token"):
            store_auth_response(response)
            return redirect(url_for("dashboard.index"))
        return render_template(
            "auth_login.html",
            notice="Check your email to confirm your account, then log in.",
        )
    except supabase.SupabaseError as error:
        return render_template("auth_signup.html", error=str(error)), 400


@auth_bp.get("/forgot-password")
def forgot_password():
    return render_template("auth_forgot_password.html")


@auth_bp.post("/forgot-password")
def forgot_password_submit():
    email = request.form.get("email", "").strip().lower()
    if not email:
        return render_template(
            "auth_forgot_password.html", error="Enter your email address."
        ), 400
    try:
        supabase.send_password_reset(
            email, url_for("auth.reset_password", _external=True)
        )
    except supabase.SupabaseError as error:
        return render_template("auth_forgot_password.html", error=str(error)), 400
    return render_template(
        "auth_forgot_password.html",
        notice="If an account exists for that email, a password-reset link is on its way.",
    )


@auth_bp.get("/reset-password")
def reset_password():
    return render_template("auth_reset_password.html")


@auth_bp.post("/api/reset-password")
def reset_password_submit():
    payload = request.get_json(silent=True) or {}
    password = payload.get("password", "")
    access_token = payload.get("access_token", "")
    if not isinstance(password, str) or len(password) < 8:
        return jsonify(error="Use a password with at least 8 characters."), 400
    if not isinstance(access_token, str) or not access_token:
        return jsonify(error="The reset link is invalid or expired."), 400
    try:
        supabase.update_password(access_token, password)
    except supabase.SupabaseError as error:
        return jsonify(error=str(error)), 400
    return jsonify(ok=True)


@auth_bp.get("/logout")
def logout():
    handle = session.pop("auth_session_id", None)
    if handle:
        with current_app.extensions["auth_session_engine"].begin() as connection:
            connection.execute(delete(auth_sessions).where(auth_sessions.c.id == handle))
    session.clear()
    return redirect(url_for("auth.login"))


@auth_bp.route("/test-login", methods=["GET", "POST"])
def test_login():
    if not current_app.config.get("TEST_LOGIN_ENABLED") or not _is_local_request():
        return "Not found", 404
    if request.method == "POST":
        supplied = request.form.get("password", "")
        expected = current_app.config.get("TEST_LOGIN_PASSWORD", "")
        if expected and hmac.compare_digest(supplied, expected):
            session.clear()
            session["test_mode"] = True
            return redirect(url_for("dashboard.index"))
        return render_template("test_login.html", error="Incorrect test-run password."), 400
    return render_template("test_login.html")


@auth_bp.get("/test-logout")
def test_logout():
    if session.get("test_mode"):
        session.clear()
    return redirect(url_for("auth.test_login"))


def _is_local_request() -> bool:
    return request.remote_addr in {"127.0.0.1", "::1", "localhost"}


def load_auth_session(handle: str):
    engine = current_app.extensions["auth_session_engine"]
    with engine.begin() as connection:
        record = connection.execute(
            select(auth_sessions).where(auth_sessions.c.id == handle)
        ).mappings().first()
        if not record:
            return None
        if record["expires_at"].timestamp() <= time.time() + 60:
            if not record["refresh_token"]:
                connection.execute(delete(auth_sessions).where(auth_sessions.c.id == handle))
                return None
            refreshed = supabase.refresh_session(record["refresh_token"])
            user = refreshed.get("user") or {}
            values = {
                "access_token": refreshed["access_token"],
                "refresh_token": refreshed.get("refresh_token", record["refresh_token"]),
                "expires_at": datetime.fromtimestamp(supabase.token_expiry(refreshed)),
            }
            if user.get("id") != record["user_id"]:
                connection.execute(delete(auth_sessions).where(auth_sessions.c.id == handle))
                return None
            connection.execute(
                update(auth_sessions).where(auth_sessions.c.id == handle).values(**values)
            )
            record = {**record, **values}
    return record


def remove_auth_session(handle: str) -> None:
    with current_app.extensions["auth_session_engine"].begin() as connection:
        connection.execute(delete(auth_sessions).where(auth_sessions.c.id == handle))
