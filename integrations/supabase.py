from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import current_app


class SupabaseError(RuntimeError):
    pass


def _request(
    path: str,
    method: str = "GET",
    payload=None,
    access_token=None,
    admin=False,
    extra_headers=None,
):
    base_url = current_app.config.get("SUPABASE_URL", "").rstrip("/")
    publishable_key = current_app.config.get("SUPABASE_PUBLISHABLE_KEY", "")
    secret_key = current_app.config.get("SUPABASE_SECRET_KEY", "")
    key = secret_key if admin else publishable_key
    if not base_url or not key:
        raise SupabaseError(
            "Supabase is not configured. Set SUPABASE_URL and "
            + ("SUPABASE_SECRET_KEY." if admin else "SUPABASE_PUBLISHABLE_KEY.")
        )

    headers = {
        "apikey": key,
        "Authorization": "Bearer " + (access_token or key),
        "Accept": "application/json",
    }
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if extra_headers:
        headers.update(extra_headers)
    request = urllib.request.Request(
        base_url + path, data=body, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            response_body = response.read()
    except urllib.error.HTTPError as error:
        message = error.read().decode("utf-8", errors="replace")
        try:
            details = json.loads(message)
            message = (
                details.get("msg")
                or details.get("message")
                or details.get("error_description")
                or details.get("error")
                or message
            )
        except (json.JSONDecodeError, AttributeError):
            pass
        raise SupabaseError(str(message)) from error
    except urllib.error.URLError as error:
        raise SupabaseError("Could not reach Supabase: " + str(error.reason)) from error
    if not response_body:
        return None
    try:
        return json.loads(response_body)
    except json.JSONDecodeError as error:
        raise SupabaseError("Supabase returned an invalid response.") from error


def sign_up(email: str, password: str, display_name: str):
    payload = {"email": email, "password": password, "data": {"display_name": display_name}}
    return _request("/auth/v1/signup", "POST", payload)


def sign_in(email: str, password: str):
    return _request(
        "/auth/v1/token?grant_type=password",
        "POST",
        {"email": email, "password": password},
    )


def send_password_reset(email: str, redirect_to: str):
    path = "/auth/v1/recover?" + urllib.parse.urlencode({"redirect_to": redirect_to})
    return _request(path, "POST", {"email": email})


def update_password(access_token: str, password: str):
    return _request("/auth/v1/user", "PUT", {"password": password}, access_token)


def refresh_session(refresh_token: str):
    return _request(
        "/auth/v1/token?grant_type=refresh_token",
        "POST",
        {"refresh_token": refresh_token},
    )


def progress_for_user(access_token: str, user_id: str):
    query = urllib.parse.urlencode(
        {
            "select": "user_id,lesson_table,row_id,score,xp,completed,activity_completed,completed_at,updated_at",
            "user_id": "eq." + user_id,
            "order": "updated_at.desc",
        }
    )
    return _progress_pages(query, access_token=access_token)


def progress_for_lesson(access_token: str, user_id: str, lesson_table: str):
    query = urllib.parse.urlencode(
        {
            "select": "user_id,lesson_table,row_id,score,xp,completed,activity_completed,completed_at,updated_at",
            "user_id": "eq." + user_id,
            "lesson_table": "eq." + lesson_table,
        }
    )
    return _progress_pages(query, access_token=access_token)


def record_progress(access_token: str, payload: dict):
    return _request(
        "/rest/v1/rpc/record_student_progress", "POST", payload, access_token
    )


def teacher_data():
    rows = _progress_pages(
        urllib.parse.urlencode(
            {
                "select": "user_id,lesson_table,row_id,score,xp,completed,activity_completed,completed_at,updated_at",
                "order": "updated_at.desc",
            }
        ),
        admin=True,
    )
    users = []
    page = 1
    while True:
        page_users = _request(
            "/auth/v1/admin/users?"
            + urllib.parse.urlencode({"page": page, "per_page": 1000}),
            admin=True,
        )
        page_users = page_users.get("users", []) if isinstance(page_users, dict) else []
        users.extend(page_users)
        if len(page_users) < 1000:
            break
        page += 1
    return rows, users


def _progress_pages(query: str, access_token: str | None = None, admin=False):
    rows = []
    start = 0
    while True:
        page = _request(
            "/rest/v1/student_progress?" + query,
            access_token=access_token,
            admin=admin,
            extra_headers={"Range": f"{start}-{start + 999}"},
        )
        if not isinstance(page, list):
            raise SupabaseError("Supabase returned an invalid progress list.")
        rows.extend(page)
        if len(page) < 1000:
            return rows
        start += 1000


def token_expiry(auth_response: dict) -> int:
    return int(time.time()) + int(auth_response.get("expires_in", 3600))
