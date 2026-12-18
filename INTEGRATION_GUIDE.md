# Lesson Dashboard & Player Integration

## Explore and edit the City of Cities

The structural map is available at `/world/`; the no-code editor is at `/world/editor`. A **Main page** link returns to the lesson dashboard. The editor requires the configured `WORLD_EDITOR_ADMIN_EMAIL` and `WORLD_EDITOR_PASSWORD`; only that login sees the editor link or can access editor APIs. Store both in the private `~/.lesson_engine.env`, not in source control. A **City of Cities** link is also available on the lesson dashboard. The hierarchy is stored independently in the `world_nodes`, `world_applications`, and `world_revisions` tables in the existing SQLite database. `database/world_seed.json` adds any missing seeded locations without overwriting locations already edited in the world.

The seed contains the four grammar blueprint cities plus Discourse Markers City. Discourse Markers City contains five independent lessons linked to their registered lesson tables. The grammar blueprint contains Determiner City (8 districts, 12 buildings), Noun City (13 districts, 52 buildings), Adjective City (11 districts, 32 buildings), and Verb City (16 districts, 45 explicitly named buildings), with 543 listed departments and 2,119 placeholder lesson destinations. The Verb City's final summary table says 42 buildings, while its body contains 45 explicit `Building:` entries; the seed follows the named entries rather than omit three locations. No grammar explanations, examples, exercises, or games are generated. Noun and Adjective blueprint lesson lists are direct children of their buildings, matching how those lists are presented in the blueprint; Verb and Determiner lesson destinations are children of their listed departments.

In the editor, select a location to rename it, change its description or visual properties, adjust map coordinates and order, or change its parent to move it. Use the add controls to create cities, districts, buildings, departments, and lesson placeholders. Deletion requires confirmation; deleting more than ten locations also requires typing the selected location's exact name. Each saved change creates a recovery snapshot; **Undo last change** restores the most recent snapshot. Export downloads the complete hierarchy and application settings as JSON. Import validates identifiers, parent types, cycles, and lesson statuses before replacing the current world, after saving a recovery snapshot.

Lesson placeholders support a primary destination field and multiple application records (name, type, URL/route, integration method, label, and active state). World lesson nodes configured with an internal `/lessons/<registered-table>` destination open that lesson; other placeholders and application records remain configuration only and do not launch external destinations or alter course progress. Spanish navigation labels are included alongside the English labels.

The structural editor is never open to unauthenticated requests. It requires both `WORLD_EDITOR_ADMIN_EMAIL` and `WORLD_EDITOR_PASSWORD`; keep the password strong and private. Set a strong `FLASK_SECRET_KEY` for any non-local deployment. This is an application-level gate, not a replacement for the host's authentication and network controls.

## App administrator login on Render

To open the lesson app without creating a student account, add `ADMIN_EMAIL` and `ADMIN_PASSWORD` as private environment variables for the Render web service. Use an email address for `ADMIN_EMAIL` and a unique, randomly generated password for `ADMIN_PASSWORD`; do not reuse a student, Supabase, or world-editor password. Set a strong `FLASK_SECRET_KEY` as well. After saving the variables, redeploy the service and sign in at `/login` with that email and password. Admin preview sessions can explore the app but do not load or save student progress. These credentials are separate from `WORLD_EDITOR_ADMIN_EMAIL` and `WORLD_EDITOR_PASSWORD`, which continue to protect the structural editor.

The City of Cities is the only structural and visual grammar map. Dashboard progression lessons are read from `lessons_catalog` entries marked `show_on_progression`; they unlock in `order_index` order. Other lesson tables remain hidden from progression unless explicitly assigned there. Lesson 1 content, including its audio URLs, is read from the `lesson_1` table in `database/lesson_dashboard.sqlite3`; the workbook is not loaded by the app. Audio cells may contain multiple URLs separated by a newline, semicolon, comma, or vertical bar; each URL is rendered as its own audio player. It supports browser microphone recordings, replaying the learner and example recordings, and yes/no checkpoint loops. Registered disclosure-marker lessons remain independent choices in its side menu and in Discourse Markers City; they do not unlock one another. Signed-in lesson progress is stored in Supabase `student_progress`.

## One-time 15-minute call scheduler

The call scheduler is offered after a course lesson is completed, unless that student has already booked their one-time call. It stores `can_book_call`, `has_active_call`, the booking, and the evolving completed-lesson bundle in the local SQLite lesson database. Lessons completed after booking and before the call are added to the Google Calendar event. Add `GOOGLE_CREDENTIALS_JSON` (the Google auth credentials JSON object) and `GOOGLE_CALENDAR_ID` to the private `$HOME\.lesson_engine.env` file to enable live availability and booking. The calendar identity must have permission to read availability and create events on that calendar. Slots use `America/Monterrey`, are 15 minutes long, require two hours' advance notice, and follow the weekly availability configured in `integrations/google_calendar.py`. The scheduler initially shows up to three days and expands to 14 days when requested or when no near-term openings exist. Event reminders use the calendar's default settings.

## Export the local database

Run `python database/export_database.py` to export every current SQLite table and row to `bigdata_preview.xlsx`. Use `--database` and `--output` to select other paths.

## Run standalone

1. Use Python 3.10 or newer.
2. Install dependencies with `pip install -r requirements.txt`.
3. In PowerShell, copy the template outside OneDrive with `Copy-Item .env.example "$HOME\.lesson_engine.env"` and edit that file. Set `FLASK_SECRET_KEY`, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` (or legacy `SUPABASE_ANON_KEY`), and `SUPABASE_SECRET_KEY`. The project has a publishable/anon key in addition to the secret key; use the publishable key for student authentication. Keep the file private; never paste the secret key into browser code or commit it. The secret key is used only by the local teacher dashboard.
4. In the Supabase SQL Editor, run `supabase/schema.sql`. It creates `student_progress`, enables row-level security so students can only access their own rows, and adds the atomic progress-update function.
5. In Supabase Authentication settings, configure the site URL and redirect URLs for this app. Enable email confirmation and configure an email provider for verification and password-reset messages.
6. To enable the laptop-only test login, set `TEST_LOGIN_ENABLED=true` and choose a strong `TEST_LOGIN_PASSWORD` in `.env`. The login page then shows a test-mode link. This mode is restricted to localhost and never reads or writes progress. Do not use it as student authentication.
7. Run `python database/init_db.py` to initialize the local lesson-content database (optional; `app.py` also initializes it).
8. Start the student app with `python app.py`, then open `http://127.0.0.1:5000`. Students must sign up or log in before opening lessons. Existing anonymous SQLite progress is not migrated or used.
9. Start the separate private teacher app in another terminal with `python teacher_app.py`, then open `http://127.0.0.1:5001`. Set a strong `TEACHER_DASHBOARD_PASSWORD` in `.env`; the server binds only to `127.0.0.1`, requires that password, and refreshes the report every 60 seconds. Its Supabase secret key must never be exposed to students.

The teacher view uses Supabase Auth admin and database read requests, while lesson progress is written once per progress update. These requests and Auth email delivery count toward Supabase project quotas, not AI credits. The teacher dashboard's periodic refresh also consumes read/API usage; reduce or remove its refresh interval if you want to minimize requests. Review the current limits for your Supabase plan and email provider.

The local test login is intended for untracked lesson previews. For test runs that should appear in the teacher report, use a separate regular student account instead.

The app also stores its server-side authentication tokens in `%USERPROFILE%\.lesson_engine\auth_sessions.sqlite3`, outside the OneDrive workspace. Do not move that file into a synced/shared folder.

The sample lessons use public demonstration image/audio/video URLs. Replace these with your own media before production use. Mock routes under `/games`, `/quizzes`, `/speaking`, and `/vocabulary` are available, and the sample `/games/vocab-match` route includes a demo completion button.

## Add the Blueprints to an existing Flask application

1. Copy `blueprints/dashboard.py`, `blueprints/lesson.py`, and `database/init_db.py` (plus the package `__init__.py` files) into the project. Copy the dashboard/player templates and their scoped assets as well.
2. Install SQLAlchemy if it is not already present. Configure `app.extensions["lesson_engine"]` with an SQLAlchemy engine connected to the shared SQLite database, then register `dashboard_bp` and `lesson_bp`.
3. Ensure a verified Supabase-authenticated user ID is available before either Blueprint is used. The standalone app stores access and refresh tokens in its local auth-session table and does not create anonymous identities.
4. Ensure the lesson-content database contains `lessons_catalog`, `column_specifications`, and the local call-scheduler tables; initialize it with `database/init_db.py`. Configure Supabase `student_progress` by running `supabase/schema.sql`. The local SQLite progress table is retained for isolated tests and legacy integrations; it is not used by signed-in standalone students.
5. Register the `calls_bp` Blueprint in addition to the dashboard and lesson Blueprints to enable scheduler routes.
6. Replace the mock `games`, `quizzes`, `speaking`, and `vocabulary` Blueprints. Keep their URL endpoints (`games.index`, `quizzes.index`, `speaking.index`, `vocabulary.index`) or update the dashboard navigation references.
6. The optional `activity_link` column can hold a future activity URL, but lesson players currently ignore it and show no activity-launch buttons. Existing `minigame_route` and `speaking_route` columns are retained for compatibility but are not rendered.

External apps may still report activity completion with a same-origin JSON `POST` to `/api/progress`:

   ```json
   {
     "lesson_table": "lesson_foundations",
     "row_id": 1,
     "activity_completed": true,
     "score": 85
   }
   ```

   `POST {"completed": true}` marks a lesson step complete and awards its XP once. Activity completion is not required to advance through a lesson. Keep CSRF protection enabled when embedding these APIs in an authenticated production site.

## Add a dynamic lesson table

1. Add the table's name/title/order to `lessons_catalog`; use a conservative identifier such as `lesson_1_2`. For a course-progression lesson set `lesson_type = 'course'` and `show_on_progression = 1`; it appears in the dashboard and unlocks in `order_index` order. To place it in City of Cities instead, register it in the catalog and use the world editor to add a lesson node with internal destination `/lessons/<table_name>`.
2. Add every renderable column to `column_specifications` with its exact `column_name`, a supported `data_role`, a supported `render_zone`, and JSON `specs_json`. Supported interaction-only columns use `data_role = 'interaction'`; register unused columns as `ignore`.
3. Include an integer `id` column for stable row ordering and progress references. Use a `timing_rule` role for JSON timing rules (`audio_delay_ms`, `reveal_text_at_ms`, `auto_advance_ms`, `lock_continue_until_media_end`).
4. Add an optional nullable `activity_link` column to reserve a link for a future activity. The current player does not render this link; students advance through every step with Continue. Media playback and external activities do not block lesson progress.

Unregistered columns and columns marked `ignore` are skipped by the inspector. Table names are resolved through the catalog before SQLAlchemy reflects a lesson table. Creating a table alone does not publish it to either destination: it must be registered in `lessons_catalog`, and City of Cities lessons also need a world lesson node.
