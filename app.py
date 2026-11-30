"""SeniorSync: a student assignment dashboard with accounts.

Runs on SQLite on your own computer, and on Supabase (PostgreSQL) once it is
deployed: set the DATABASE_URL environment variable to your Supabase
connection string and the app uses that database instead.
"""

from datetime import date, datetime, timezone
from functools import wraps
from pathlib import Path
import os
import re
import secrets
import sqlite3

from flask import Flask, jsonify, render_template, request, session
from werkzeug.security import check_password_hash, generate_password_hash

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD_LENGTH = 8

SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    UNIQUE (user_id, name)
);
CREATE TABLE IF NOT EXISTS assignments (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    course_id INTEGER NOT NULL REFERENCES courses(id),
    title TEXT NOT NULL,
    due_date TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    completed_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS assignments_user_due_idx ON assignments(user_id, due_date);
"""

POSTGRES_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS courses (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    UNIQUE (user_id, name)
);
CREATE TABLE IF NOT EXISTS assignments (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    course_id BIGINT NOT NULL REFERENCES courses(id),
    title TEXT NOT NULL,
    due_date DATE NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS assignments_user_due_idx ON assignments(user_id, due_date);
-- Supabase exposes tables in the public schema through its own web API.
-- SeniorSync only talks to the database through Flask, so turn on Row Level
-- Security with no policies: that blocks the Supabase web API from reading
-- these tables, while the app's direct database connection still works.
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
ALTER TABLE courses ENABLE ROW LEVEL SECURITY;
ALTER TABLE assignments ENABLE ROW LEVEL SECURITY;
"""


class Database:
    """A tiny wrapper so the same SQL runs on SQLite (local) and PostgreSQL (Supabase).

    Write queries with ? placeholders; they are converted for PostgreSQL.
    """

    def __init__(self, url=None, sqlite_path=None):
        self.url = url
        self.sqlite_path = sqlite_path
        self.is_postgres = bool(url)

    def connect(self):
        if self.is_postgres:
            import psycopg
            from psycopg.rows import dict_row

            # prepare_threshold=None keeps this working with Supabase's connection pooler.
            return psycopg.connect(self.url, row_factory=dict_row, prepare_threshold=None)
        conn = sqlite3.connect(self.sqlite_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _sql(self, sql):
        return sql.replace("?", "%s") if self.is_postgres else sql

    def run(self, sql, params=()):
        """Run one statement and return every row as a plain dict."""
        conn = self.connect()
        try:
            cursor = conn.execute(self._sql(sql), params)
            rows = [clean_row(row) for row in cursor.fetchall()] if cursor.description else []
            conn.commit()
            return rows, cursor.rowcount
        finally:
            conn.close()

    def all(self, sql, params=()):
        return self.run(sql, params)[0]

    def one(self, sql, params=()):
        rows = self.all(sql, params)
        return rows[0] if rows else None

    def setup(self):
        conn = self.connect()
        try:
            if self.is_postgres:
                conn.execute(POSTGRES_SCHEMA)
            else:
                columns = {row[1] for row in conn.execute("PRAGMA table_info(courses)")}
                if columns and "user_id" not in columns:
                    raise RuntimeError(
                        f"{self.sqlite_path} was made by the older version of SeniorSync "
                        "(before accounts existed). Delete that file and start the app again."
                    )
                conn.executescript(SQLITE_SCHEMA)
            conn.commit()
        finally:
            conn.close()


def clean_row(row):
    """Turn a database row into a dict of JSON-friendly values."""
    item = dict(row)
    for key, value in item.items():
        if isinstance(value, datetime):
            item[key] = value.isoformat(timespec="seconds")
        elif isinstance(value, date):
            item[key] = value.isoformat()
    return item


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)

    database_url = os.environ.get("DATABASE_URL")
    secret_key = os.environ.get("SECRET_KEY")
    if database_url and not secret_key:
        raise RuntimeError("Set the SECRET_KEY environment variable before running with DATABASE_URL.")

    app.config.from_mapping(
        DATABASE=os.environ.get(
            "SENIORSYNC_DB", str(Path(app.instance_path) / "seniorsync.sqlite3")
        ),
        DATABASE_URL=database_url,
        # Without SECRET_KEY (local use only) you get a random key, which just
        # means you have to log in again after restarting the app.
        SECRET_KEY=secret_key or secrets.token_hex(32),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # Only send the login cookie over HTTPS once deployed.
        SESSION_COOKIE_SECURE=bool(database_url),
        PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 14,  # stay logged in for two weeks
    )
    if test_config:
        app.config.update(test_config)

    db = Database(url=app.config["DATABASE_URL"], sqlite_path=app.config["DATABASE"])
    db.setup()
    app.extensions["seniorsync_db"] = db

    # ---------- helpers ----------

    def error(message, status=400):
        return jsonify(error=message), status

    def login_required(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if "user_id" not in session:
                return error("Please log in first.", 401)
            return view(*args, **kwargs)
        return wrapper

    def current_user_id():
        return session["user_id"]

    def decorate(item):
        days_left = (date.fromisoformat(item["due_date"]) - date.today()).days
        item["days_left"] = days_left
        item["urgency"] = (
            "completed" if item["completed_at"] else
            "overdue" if days_left < 0 else
            "due-soon" if days_left <= 3 else "upcoming"
        )
        return item

    def read_text(data, key, max_length, required=True):
        value = str(data.get(key, "")).strip()
        if required and not value:
            return None
        if len(value) > max_length:
            return None
        return value

    def course_id_for(user_id, name):
        db.run(
            "INSERT INTO courses(user_id, name) VALUES (?, ?) ON CONFLICT (user_id, name) DO NOTHING",
            (user_id, name),
        )
        return db.one("SELECT id FROM courses WHERE user_id = ? AND name = ?", (user_id, name))["id"]

    def find_assignment(user_id, assignment_id):
        return db.one(
            """SELECT a.id, a.title, a.due_date, a.notes, a.completed_at, c.name AS course
               FROM assignments AS a JOIN courses AS c ON c.id = a.course_id
               WHERE a.id = ? AND a.user_id = ?""",
            (assignment_id, user_id),
        )

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    @app.before_request
    def require_json_for_changes():
        # Browsers can't send a cross-site JSON request without permission, so
        # requiring JSON on every change also protects against forged requests.
        if request.method in {"POST", "PATCH", "PUT", "DELETE"} and not request.is_json:
            return error("Send the request as JSON.", 415)
        return None

    # ---------- pages ----------

    @app.get("/")
    def home():
        return render_template("index.html")

    # ---------- accounts ----------

    @app.post("/api/signup")
    def signup():
        data = request.get_json(silent=True) or {}
        email = str(data.get("email", "")).strip().lower()
        password = str(data.get("password", ""))
        if not EMAIL_PATTERN.match(email) or len(email) > 254:
            return error("Enter a valid email address.")
        if len(password) < MIN_PASSWORD_LENGTH or len(password) > 200:
            return error(f"Use a password with at least {MIN_PASSWORD_LENGTH} characters.")
        if db.one("SELECT id FROM users WHERE email = ?", (email,)):
            return error("An account with that email already exists. Try logging in.", 409)
        user = db.one(
            "INSERT INTO users(email, password_hash) VALUES (?, ?) RETURNING id",
            (email, generate_password_hash(password)),
        )
        session.clear()
        session.permanent = True
        session["user_id"] = user["id"]
        session["email"] = email
        return jsonify(email=email), 201

    @app.post("/api/login")
    def login():
        data = request.get_json(silent=True) or {}
        email = str(data.get("email", "")).strip().lower()
        password = str(data.get("password", ""))
        user = db.one("SELECT id, password_hash FROM users WHERE email = ?", (email,))
        if not user or not check_password_hash(user["password_hash"], password):
            # Same message either way, so nobody can test which emails have accounts.
            return error("That email and password don't match.", 401)
        session.clear()
        session.permanent = True
        session["user_id"] = user["id"]
        session["email"] = email
        return jsonify(email=email)

    @app.post("/api/logout")
    def logout():
        session.clear()
        return jsonify(ok=True)

    @app.get("/api/me")
    def me():
        if "user_id" not in session:
            return jsonify(logged_in=False)
        return jsonify(logged_in=True, email=session.get("email"))

    # ---------- assignments ----------

    @app.get("/api/assignments")
    @login_required
    def list_assignments():
        rows = db.all(
            """SELECT a.id, a.title, a.due_date, a.notes, a.completed_at, c.name AS course
               FROM assignments AS a JOIN courses AS c ON c.id = a.course_id
               WHERE a.user_id = ?
               ORDER BY (a.completed_at IS NOT NULL), a.due_date, a.id""",
            (current_user_id(),),
        )
        return jsonify([decorate(row) for row in rows])

    @app.post("/api/assignments")
    @login_required
    def add_assignment():
        data = request.get_json(silent=True) or {}
        title = read_text(data, "title", 120)
        course = read_text(data, "course", 80)
        notes = read_text(data, "notes", 1000, required=False)
        due_text = str(data.get("due_date", "")).strip()
        if title is None or course is None:
            return error("Enter a title (1-120 characters) and course (1-80 characters).")
        if notes is None:
            return error("Keep notes under 1000 characters.")
        try:
            date.fromisoformat(due_text)
        except ValueError:
            return error("Enter a valid due date (YYYY-MM-DD).")
        user_id = current_user_id()
        new = db.one(
            """INSERT INTO assignments(user_id, course_id, title, due_date, notes)
               VALUES (?, ?, ?, ?, ?) RETURNING id""",
            (user_id, course_id_for(user_id, course), title, due_text, notes),
        )
        return jsonify(id=new["id"]), 201

    @app.patch("/api/assignments/<int:assignment_id>")
    @login_required
    def update_assignment(assignment_id):
        """Edit any of: title, course, due_date, notes, completed."""
        data = request.get_json(silent=True) or {}
        user_id = current_user_id()
        if not find_assignment(user_id, assignment_id):
            return error("Assignment not found.", 404)

        changes = {}
        if "title" in data:
            changes["title"] = read_text(data, "title", 120)
            if changes["title"] is None:
                return error("Enter a title (1-120 characters).")
        if "course" in data:
            course = read_text(data, "course", 80)
            if course is None:
                return error("Enter a course (1-80 characters).")
            changes["course_id"] = course_id_for(user_id, course)
        if "due_date" in data:
            due_text = str(data["due_date"]).strip()
            try:
                date.fromisoformat(due_text)
            except ValueError:
                return error("Enter a valid due date (YYYY-MM-DD).")
            changes["due_date"] = due_text
        if "notes" in data:
            changes["notes"] = read_text(data, "notes", 1000, required=False)
            if changes["notes"] is None:
                return error("Keep notes under 1000 characters.")
        if "completed" in data:
            if not isinstance(data["completed"], bool):
                return error("completed must be true or false.")
            changes["completed_at"] = (
                datetime.now(timezone.utc).isoformat(timespec="seconds") if data["completed"] else None
            )
        if not changes:
            return error("Nothing to change.")

        # Column names come from the fixed keys above, never from the request.
        assignments = ", ".join(f"{column} = ?" for column in changes)
        db.run(
            f"UPDATE assignments SET {assignments} WHERE id = ? AND user_id = ?",
            (*changes.values(), assignment_id, user_id),
        )
        return jsonify(decorate(find_assignment(user_id, assignment_id)))

    @app.delete("/api/assignments/<int:assignment_id>")
    @login_required
    def delete_assignment(assignment_id):
        _, deleted = db.run(
            "DELETE FROM assignments WHERE id = ? AND user_id = ?",
            (assignment_id, current_user_id()),
        )
        if deleted == 0:
            return error("Assignment not found.", 404)
        return jsonify(deleted=assignment_id)

    @app.get("/api/summary")
    @login_required
    def summary():
        rows = db.all(
            "SELECT due_date, completed_at FROM assignments WHERE user_id = ?",
            (current_user_id(),),
        )
        decorated = [decorate(row) for row in rows]
        return jsonify(
            total=len(decorated),
            completed=sum(item["urgency"] == "completed" for item in decorated),
            due_soon=sum(item["urgency"] == "due-soon" for item in decorated),
            overdue=sum(item["urgency"] == "overdue" for item in decorated),
        )

    return app


app = create_app()

if __name__ == "__main__":
    # Port 5001 avoids macOS AirPlay Receiver, which already listens on port 5000.
    app.run(debug=True, port=5001)
