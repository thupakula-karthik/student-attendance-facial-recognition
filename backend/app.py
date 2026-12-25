
import os
import io
import json
import secrets
from datetime import datetime, timedelta, date
from functools import wraps
from contextlib import contextmanager
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
load_dotenv()

import cv2
import numpy as np
import psycopg2
from psycopg2.extras import RealDictCursor
import jwt

from flask import Flask, request, jsonify, send_file, make_response
from werkzeug.security import generate_password_hash, check_password_hash
from openpyxl import Workbook


app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 12 * 1024 * 1024

DATABASE_URL = os.getenv("DATABASE_URL", "")
JWT_SECRET = os.getenv("JWT_SECRET", "")
SECRET_KEY = os.getenv("SECRET_KEY", "")
app.secret_key = SECRET_KEY

ALLOWED_ORIGINS = [
    x.strip()
    for x in os.getenv("ALLOWED_ORIGINS", "*").split(",")
    if x.strip()
]

MODEL_DIR = os.path.join(os.path.dirname(__file__), "models")
DETECTOR_PATH = os.path.join(MODEL_DIR, "face_detection_yunet_2023mar.onnx")
RECOGNIZER_PATH = os.path.join(MODEL_DIR, "face_recognition_sface_2021dec.onnx")

_detector = None
_recognizer = None
_schema_ready = False


# =========================================================
# DATABASE
# =========================================================

def db_connect():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not configured")

    return psycopg2.connect(
        DATABASE_URL,
        sslmode="require",
        cursor_factory=RealDictCursor
    )


@contextmanager
def db():
    conn = db_connect()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def ensure_schema():
    global _schema_ready

    if _schema_ready:
        return

    with db() as conn:
        with conn.cursor() as cur:

            cur.execute("""
            CREATE TABLE IF NOT EXISTS management_users (
                id SERIAL PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TIMESTAMPTZ DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS teachers (
                id SERIAL PRIMARY KEY,
                name TEXT NOT NULL,
                department TEXT NOT NULL,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                active BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMPTZ DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS parents (
                id SERIAL PRIMARY KEY,
                name TEXT NOT NULL,
                username TEXT UNIQUE NOT NULL,
                mobile TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TIMESTAMPTZ DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS students (
                student_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                department TEXT NOT NULL,
                parent_id INTEGER REFERENCES parents(id) ON DELETE SET NULL,
                created_at TIMESTAMPTZ DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS face_templates (
                id BIGSERIAL PRIMARY KEY,
                student_id TEXT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
                embedding JSONB NOT NULL,
                created_at TIMESTAMPTZ DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS class_sessions (
                id SERIAL PRIMARY KEY,
                subject TEXT NOT NULL,
                session_date DATE NOT NULL,
                session_time TIME NOT NULL,
                teacher_id INTEGER REFERENCES teachers(id),
                created_at TIMESTAMPTZ DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS attendance_records (
                id BIGSERIAL PRIMARY KEY,
                session_id INTEGER NOT NULL REFERENCES class_sessions(id) ON DELETE CASCADE,
                student_id TEXT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
                status TEXT NOT NULL CHECK(status IN ('Present','Absent')),
                marked_at TIMESTAMPTZ DEFAULT NOW(),
                UNIQUE(session_id, student_id)
            );

            CREATE TABLE IF NOT EXISTS monthly_notifications (
                id BIGSERIAL PRIMARY KEY,
                parent_id INTEGER NOT NULL REFERENCES parents(id),
                student_id TEXT NOT NULL REFERENCES students(student_id),
                month_key TEXT NOT NULL,
                sent_at TIMESTAMPTZ DEFAULT NOW(),
                UNIQUE(parent_id, student_id, month_key)
            );

            ALTER TABLE students
                ADD COLUMN IF NOT EXISTS branch TEXT;

            ALTER TABLE students
                ADD COLUMN IF NOT EXISTS study_year TEXT;

            ALTER TABLE students
                ADD COLUMN IF NOT EXISTS section TEXT;

            ALTER TABLE students
                ADD COLUMN IF NOT EXISTS student_mobile TEXT;

            ALTER TABLE teachers
                ADD COLUMN IF NOT EXISTS mobile TEXT;

            ALTER TABLE teachers
                ADD COLUMN IF NOT EXISTS assigned_branch TEXT;

            ALTER TABLE teachers
                ADD COLUMN IF NOT EXISTS subject TEXT;

            ALTER TABLE class_sessions
                ADD COLUMN IF NOT EXISTS branch TEXT;

            -- New column required for Branch + Year session filtering.
            ALTER TABLE class_sessions
                ADD COLUMN IF NOT EXISTS study_year TEXT;

            UPDATE students
            SET branch = department
            WHERE branch IS NULL OR TRIM(branch) = '';

            UPDATE teachers
            SET assigned_branch = department
            WHERE assigned_branch IS NULL OR TRIM(assigned_branch) = '';

            CREATE INDEX IF NOT EXISTS idx_sessions_date
            ON class_sessions(session_date);

            CREATE INDEX IF NOT EXISTS idx_attendance_student
            ON attendance_records(student_id);

            CREATE INDEX IF NOT EXISTS idx_students_branch_year
            ON students(branch, study_year);

            CREATE INDEX IF NOT EXISTS idx_students_parent
            ON students(parent_id);

            CREATE INDEX IF NOT EXISTS idx_sessions_branch_year
            ON class_sessions(branch, study_year);
            """)

            manager_user = os.getenv("MANAGEMENT_USERNAME", "manager")
            manager_pass = os.getenv("MANAGEMENT_PASSWORD", "")

            if manager_pass:
                cur.execute("""
                    INSERT INTO management_users(username, password_hash)
                    VALUES (%s, %s)
                    ON CONFLICT(username) DO NOTHING
                """, (
                    manager_user,
                    generate_password_hash(manager_pass)
                ))

    _schema_ready = True


@app.before_request
def setup_request():
    if request.path != "/health" and request.method != "OPTIONS":
        ensure_schema()


@app.after_request
def cors(response):
    origin = request.headers.get("Origin", "")

    if "*" in ALLOWED_ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = "*"
    elif origin and origin in ALLOWED_ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"

    response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"

    return response


@app.route("/<path:path>", methods=["OPTIONS"])
@app.route("/", methods=["OPTIONS"])
def options(path=None):
    return make_response("", 204)


# =========================================================
# AUTHENTICATION
# =========================================================

def issue_token(user_id, role, name):
    if not JWT_SECRET:
        raise RuntimeError("JWT_SECRET is not configured")

    now = datetime.utcnow()

    return jwt.encode(
        {
            "sub": str(user_id),
            "role": role,
            "name": name,
            "iat": now,
            "exp": now + timedelta(hours=12)
        },
        JWT_SECRET,
        algorithm="HS256"
    )


def current_user():
    header = request.headers.get("Authorization", "")

    if not header.startswith("Bearer ") or not JWT_SECRET:
        return None

    try:
        return jwt.decode(
            header[7:],
            JWT_SECRET,
            algorithms=["HS256"]
        )
    except Exception:
        return None


def roles_required(*roles):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = current_user()

            if not user:
                return jsonify(error="Please log in again."), 401

            if user.get("role") not in roles:
                return jsonify(
                    error="You do not have permission for this action."
                ), 403

            request.user = user
            return fn(*args, **kwargs)

        return wrapper
    return decorator


def json_error(exc, status=400):
    return jsonify(error=str(exc)), status


@app.get("/health")
def health():
    return jsonify(
        status="ok",
        service="student-attendance-api"
    )


@app.post("/auth/login")
def login():
    data = request.get_json(silent=True) or {}

    role = (data.get("role") or "").lower()
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""

    if not role or not username or not password:
        return json_error("Enter your username and password.")

    table = {
        "management": "management_users",
        "teacher": "teachers",
        "parent": "parents"
    }.get(role)

    if not table:
        return json_error("Unknown portal role.")

    display_column = "name" if role != "management" else "username"
    active_condition = " AND active=TRUE" if role == "teacher" else ""

    with db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT id, username, password_hash,
                       {display_column} AS display_name
                FROM {table}
                WHERE username=%s
                {active_condition}
                """,
                (username,)
            )
            row = cur.fetchone()

    if not row or not check_password_hash(row["password_hash"], password):
        return json_error("Invalid username or password.", 401)

    token = issue_token(
        row["id"],
        role,
        row["display_name"]
    )

    return jsonify(
        token=token,
        role=role,
        name=row["display_name"]
    )


@app.post("/auth/change-password")
@roles_required("management", "teacher", "parent")
def change_password():
    data = request.get_json(silent=True) or {}

    old = data.get("old_password") or ""
    new = data.get("new_password") or ""

    if len(new) < 8:
        return json_error(
            "New password must contain at least 8 characters."
        )

    user = request.user

    table = {
        "management": "management_users",
        "teacher": "teachers",
        "parent": "parents"
    }[user["role"]]

    with db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT password_hash FROM {table} WHERE id=%s",
                (int(user["sub"]),)
            )
            row = cur.fetchone()

            if not row or not check_password_hash(row["password_hash"], old):
                return json_error("Current password is incorrect.", 401)

            cur.execute(
                f"UPDATE {table} SET password_hash=%s WHERE id=%s",
                (
                    generate_password_hash(new),
                    int(user["sub"])
                )
            )

    return jsonify(message="Password updated successfully.")


# =========================================================
# FACIAL RECOGNITION MODELS
# =========================================================

def face_models():
    global _detector, _recognizer

    if _detector is None or _recognizer is None:
        if not (
            os.path.exists(DETECTOR_PATH)
            and os.path.exists(RECOGNIZER_PATH)
        ):
            raise RuntimeError(
                "YuNet/SFace ONNX files are missing. "
                "Run download_models.py before deployment."
            )

        _detector = cv2.FaceDetectorYN.create(
            DETECTOR_PATH,
            "",
            (320, 320),
            0.7,
            0.3,
            5000
        )

        _recognizer = cv2.FaceRecognizerSF.create(
            RECOGNIZER_PATH,
            ""
        )

    return _detector, _recognizer


def extract_embedding(image_bytes):
    detector, recognizer = face_models()

    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    image = cv2.imdecode(arr, cv2.IMREAD_COLOR)

    if image is None:
        raise ValueError("The uploaded image could not be read.")

    h, w = image.shape[:2]
    detector.setInputSize((w, h))

    _, faces = detector.detect(image)

    if faces is None or len(faces) != 1:
        raise ValueError(
            "Please capture an image with exactly one face clearly visible."
        )

    aligned = recognizer.alignCrop(image, faces[0])
    feature = recognizer.feature(aligned).flatten().astype(float)

    return feature.tolist()


# =========================================================
# MANAGEMENT OVERVIEW
# =========================================================

@app.get("/management/overview")
@roles_required("management")
def management_overview():
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    (SELECT COUNT(*) FROM students) students,
                    (SELECT COUNT(*) FROM teachers WHERE active=TRUE) teachers,
                    (SELECT COUNT(*) FROM parents) parents,
                    (SELECT COUNT(*) FROM class_sessions) sessions
            """)
            return jsonify(cur.fetchone())


# =========================================================
# MANAGEMENT: TEACHERS
# =========================================================

@app.get("/management/teachers")
@roles_required("management")
def list_teachers():
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    id, name, department, subject,
                    assigned_branch, mobile, username, active
                FROM teachers
                ORDER BY name
            """)
            return jsonify(teachers=cur.fetchall())


@app.post("/management/teachers")
@roles_required("management")
def create_teacher():
    d = request.get_json(silent=True) or {}

    name = (d.get("name") or "").strip()
    department = (
        d.get("assigned_branch") or d.get("department") or ""
    ).strip()
    assigned_branch = (
        d.get("assigned_branch") or d.get("department") or ""
    ).strip()
    subject = (d.get("subject") or "").strip()
    mobile = (d.get("mobile") or "").strip()
    username = (d.get("username") or "").strip()
    password = d.get("password") or ""

    if not all([name, department, username, password]):
        return json_error(
            "Enter teacher name, assigned branch, username and password."
        )

    if len(password) < 8:
        return json_error(
            "Teacher password must contain at least 8 characters."
        )

    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO teachers
                    (
                        name, department, subject, assigned_branch,
                        mobile, username, password_hash
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                """, (
                    name,
                    department,
                    subject,
                    assigned_branch,
                    mobile,
                    username,
                    generate_password_hash(password)
                ))

                new_id = cur.fetchone()["id"]

        return jsonify(
            message="Teacher account created.",
            id=new_id
        ), 201

    except psycopg2.errors.UniqueViolation:
        return json_error(
            "That teacher username already exists.",
            409
        )


@app.put("/management/teachers/<int:teacher_id>")
@roles_required("management")
def update_teacher(teacher_id):
    d = request.get_json(silent=True) or {}

    password = d.get("password")
    if password and len(password) < 8:
        return json_error("Password must contain at least 8 characters.")

    assigned_branch = d.get("assigned_branch")
    department = d.get("department") or assigned_branch

    password_hash = (
        generate_password_hash(password) if password else None
    )

    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE teachers
                SET
                    name=COALESCE(%s, name),
                    department=COALESCE(%s, department),
                    subject=COALESCE(%s, subject),
                    assigned_branch=COALESCE(%s, assigned_branch),
                    mobile=COALESCE(%s, mobile),
                    active=COALESCE(%s, active),
                    password_hash=COALESCE(%s, password_hash)
                WHERE id=%s
            """, (
                d.get("name"),
                department,
                d.get("subject"),
                assigned_branch,
                d.get("mobile"),
                d.get("active"),
                password_hash,
                teacher_id
            ))

            if cur.rowcount == 0:
                return json_error("Teacher not found.", 404)

    return jsonify(message="Teacher updated.")


# =========================================================
# MANAGEMENT: PARENTS
# =========================================================

@app.get("/management/parents")
@roles_required("management")
def list_parents():
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    p.id, p.name, p.username, p.mobile,
                    COUNT(s.student_id) AS linked_students
                FROM parents p
                LEFT JOIN students s ON s.parent_id=p.id
                GROUP BY p.id, p.name, p.username, p.mobile
                ORDER BY p.name
            """)
            return jsonify(parents=cur.fetchall())


@app.post("/management/parents")
@roles_required("management")
def create_parent():
    d = request.get_json(silent=True) or {}

    name = (d.get("name") or "").strip()
    username = (d.get("username") or "").strip()
    mobile = (d.get("mobile") or "").strip()
    password = d.get("password") or ""

    if not all([name, username, mobile, password]):
        return json_error("Enter all parent details.")

    if len(password) < 8:
        return json_error(
            "Parent password must contain at least 8 characters."
        )

    try:
        with db() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO parents
                    (name, username, mobile, password_hash)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id
                """, (
                    name,
                    username,
                    mobile,
                    generate_password_hash(password)
                ))
                parent_id = cur.fetchone()["id"]

        return jsonify(
            message="Parent account created.",
            id=parent_id
        ), 201

    except psycopg2.errors.UniqueViolation:
        return json_error("That parent username already exists.", 409)


@app.put("/management/parents/<int:parent_id>")
@roles_required("management")
def update_parent(parent_id):
    d = request.get_json(silent=True) or {}

    password = d.get("password")
    if password and len(password) < 8:
        return json_error(
            "Password must contain at least 8 characters."
        )

    password_hash = (
        generate_password_hash(password) if password else None
    )

    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE parents
                SET
                    name=COALESCE(%s, name),
                    mobile=COALESCE(%s, mobile),
                    password_hash=COALESCE(%s, password_hash)
                WHERE id=%s
            """, (
                d.get("name"),
                d.get("mobile"),
                password_hash,
                parent_id
            ))

            if cur.rowcount == 0:
                return json_error("Parent not found.", 404)

    return jsonify(message="Parent account updated.")


# =========================================================
# MANAGEMENT: STUDENTS
# =========================================================

@app.get("/management/students")
@roles_required("management")
def list_students():
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    s.student_id,
                    s.name,
                    s.department,
                    COALESCE(NULLIF(s.branch, ''), s.department) AS branch,
                    s.study_year,
                    s.section,
                    s.student_mobile,
                    s.parent_id,
                    p.name AS parent_name,
                    p.mobile AS parent_mobile,
                    p.username AS parent_username,
                    (
                        SELECT COUNT(*)
                        FROM face_templates f
                        WHERE f.student_id=s.student_id
                    ) AS face_samples
                FROM students s
                LEFT JOIN parents p ON p.id=s.parent_id
                ORDER BY
                    COALESCE(NULLIF(s.branch, ''), s.department),
                    s.study_year,
                    s.name
            """)
            return jsonify(students=cur.fetchall())


@app.post("/management/students")
@roles_required("management")
def create_student():
    d = request.form

    student_id = (d.get("student_id") or "").strip()
    name = (d.get("name") or "").strip()

    branch = (
        d.get("branch") or d.get("department") or ""
    ).strip()

    department = (
        d.get("department") or d.get("branch") or ""
    ).strip()

    study_year = (d.get("study_year") or "").strip()

    # Section is optional. It is retained only for old database compatibility.
    section = (d.get("section") or "").strip() or None

    student_mobile = (d.get("student_mobile") or "").strip()

    parent_name = (d.get("parent_name") or "").strip()
    parent_mobile = (d.get("parent_mobile") or "").strip()
    parent_username = (d.get("parent_username") or "").strip()
    parent_password = d.get("parent_password") or ""

    legacy_parent_id = d.get("parent_id") or None
    files = request.files.getlist("face_images")

    if not all([student_id, name, branch, study_year]):
        return json_error(
            "Enter student ID, name, branch and year."
        )

    if not files:
        return json_error(
            "Capture at least one face image before registering the student."
        )

    if not legacy_parent_id and not all([
        parent_name, parent_mobile, parent_username
    ]):
        return json_error(
            "Enter parent name, mobile number and Parent User ID."
        )

    embeddings = []

    try:
        for file in files[:8]:
            if file and file.filename:
                embeddings.append(extract_embedding(file.read()))

        if not embeddings:
            return json_error("No valid face samples were received.")

        with db() as conn:
            with conn.cursor() as cur:
                parent_id = None

                if legacy_parent_id:
                    cur.execute("""
                        SELECT id FROM parents WHERE id=%s
                    """, (int(legacy_parent_id),))

                    parent_row = cur.fetchone()

                    if not parent_row:
                        return json_error(
                            "Selected parent account was not found."
                        )

                    parent_id = parent_row["id"]

                else:
                    cur.execute("""
                        SELECT id, name, mobile
                        FROM parents
                        WHERE username=%s
                        FOR UPDATE
                    """, (parent_username,))

                    existing_parent = cur.fetchone()

                    if existing_parent:
                        if existing_parent["mobile"] != parent_mobile:
                            return json_error(
                                "This Parent User ID is already registered "
                                "with a different mobile number. "
                                "Check the parent details."
                            )

                        parent_id = existing_parent["id"]

                    else:
                        if len(parent_password) < 8:
                            return json_error(
                                "For a new parent account, enter a password "
                                "of at least 8 characters."
                            )

                        cur.execute("""
                            INSERT INTO parents
                            (name, username, mobile, password_hash)
                            VALUES (%s, %s, %s, %s)
                            RETURNING id
                        """, (
                            parent_name,
                            parent_username,
                            parent_mobile,
                            generate_password_hash(parent_password)
                        ))

                        parent_id = cur.fetchone()["id"]

                cur.execute("""
                    INSERT INTO students
                    (
                        student_id, name, department, branch,
                        study_year, section, student_mobile, parent_id
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """, (
                    student_id,
                    name,
                    department,
                    branch,
                    study_year,
                    section,
                    student_mobile,
                    parent_id
                ))

                for embedding in embeddings:
                    cur.execute("""
                        INSERT INTO face_templates
                        (student_id, embedding)
                        VALUES (%s, %s::jsonb)
                    """, (
                        student_id,
                        json.dumps(embedding)
                    ))

        return jsonify(
            message=(
                f"Student registered successfully with "
                f"{len(embeddings)} face sample(s)."
            ),
            student_id=student_id,
            parent_id=parent_id
        ), 201

    except ValueError as exc:
        return json_error(exc)

    except psycopg2.errors.UniqueViolation:
        return json_error(
            "Student ID or Parent User ID already exists. "
            "Check the entered details.",
            409
        )

    except (TypeError, ValueError) as exc:
        return json_error(exc)


@app.delete("/management/students/<student_id>")
@roles_required("management")
def delete_student(student_id):
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM students WHERE student_id=%s",
                (student_id,)
            )

            if cur.rowcount == 0:
                return json_error("Student not found.", 404)

    return jsonify(
        message=(
            "Student, associated face templates and attendance records "
            "were deleted."
        )
    )


# =========================================================
# TEACHER: REGISTERED BRANCHES
# =========================================================

@app.get("/teacher/branches")
@roles_required("teacher")
def teacher_branches():
    """
    Return every branch currently registered for students.
    Teachers are allowed to choose any registered branch.
    """
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT DISTINCT
                    COALESCE(NULLIF(TRIM(branch), ''), TRIM(department)) AS branch
                FROM students
                WHERE COALESCE(
                    NULLIF(TRIM(branch), ''),
                    NULLIF(TRIM(department), '')
                ) IS NOT NULL
                ORDER BY branch
            """)
            rows = cur.fetchall()

    return jsonify(branches=rows)


# =========================================================
# TEACHER: CLASS SESSIONS
# =========================================================

@app.get("/teacher/sessions")
@roles_required("teacher")
def teacher_sessions():
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    id, subject, session_date, session_time,
                    branch, study_year
                FROM class_sessions
                WHERE teacher_id=%s
                ORDER BY session_date DESC, id DESC
            """, (int(request.user["sub"]),))

            rows = cur.fetchall()

    return jsonify(
        sessions=[
            {
                **r,
                "session_date": str(r["session_date"]),
                "session_time": str(r["session_time"])
            }
            for r in rows
        ]
    )


@app.post("/teacher/sessions")
@roles_required("teacher")
def create_session():
    d = request.get_json(silent=True) or {}

    subject = (d.get("subject") or "").strip()
    session_date = d.get("session_date")
    session_time = d.get("session_time")
    branch = (d.get("branch") or "").strip()
    study_year = (d.get("study_year") or "").strip()

    if not all([
        subject, session_date, session_time, branch, study_year
    ]):
        return json_error(
            "Subject, date, time, branch and year are required."
        )

    with db() as conn:
        with conn.cursor() as cur:
            # Confirm that the selected branch/year has registered students.
            cur.execute("""
                SELECT 1
                FROM students
                WHERE
                    COALESCE(NULLIF(TRIM(branch), ''), TRIM(department))=%s
                    AND TRIM(study_year)=%s
                LIMIT 1
            """, (branch, study_year))

            if not cur.fetchone():
                return json_error(
                    "No registered students found for the selected branch and year."
                )

            cur.execute("""
                INSERT INTO class_sessions
                (
                    subject, session_date, session_time,
                    teacher_id, branch, study_year
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
            """, (
                subject,
                session_date,
                session_time,
                int(request.user["sub"]),
                branch,
                study_year
            ))

            session_id = cur.fetchone()["id"]

    return jsonify(
        message="Class session created.",
        id=session_id
    ), 201


# =========================================================
# HELPER: GET AND VALIDATE SESSION
# =========================================================

def get_teacher_session(cur, session_id, teacher_id):
    cur.execute("""
        SELECT
            id, subject, session_date, session_time,
            branch, study_year
        FROM class_sessions
        WHERE id=%s AND teacher_id=%s
    """, (session_id, teacher_id))

    return cur.fetchone()


# =========================================================
# MULTI-FACE CLASSROOM RECOGNITION
# =========================================================

def recognise_and_mark(session_id, image_bytes, teacher_id):
    detector, recognizer = face_models()

    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    image = cv2.imdecode(arr, cv2.IMREAD_COLOR)

    if image is None:
        raise ValueError("The camera image could not be read.")

    height, width = image.shape[:2]
    detector.setInputSize((width, height))

    _, faces = detector.detect(image)

    results = []
    detected_count = 0

    with db() as conn:
        with conn.cursor() as cur:

            session = get_teacher_session(
                cur, session_id, teacher_id
            )

            if not session:
                return {
                    "status": "error",
                    "message": "Class session not found."
                }

            branch = session["branch"]
            study_year = session["study_year"]

            if not branch or not study_year:
                return {
                    "status": "error",
                    "message": (
                        "This session does not have a branch and year. "
                        "Create a new session with both details."
                    )
                }

            # Load face templates ONLY for this session's branch and year.
            cur.execute("""
                SELECT
                    f.student_id,
                    f.embedding,
                    s.name
                FROM face_templates f
                JOIN students s ON s.student_id=f.student_id
                WHERE
                    COALESCE(NULLIF(TRIM(s.branch), ''), TRIM(s.department))=%s
                    AND TRIM(s.study_year)=%s
            """, (branch, study_year))

            templates = cur.fetchall()

            cur.execute("""
                SELECT student_id, status
                FROM attendance_records
                WHERE session_id=%s
            """, (session_id,))

            attendance_status = {
                r["student_id"]: r["status"]
                for r in cur.fetchall()
            }

            
            claimed_this_frame = set()

            if faces is not None:
                detected_count = len(faces)

                for face in faces:
                    bbox = [
                        int(round(value))
                        for value in face[:4]
                    ]

                    try:
                        aligned = recognizer.alignCrop(image, face)

                        embedding = recognizer.feature(
                            aligned
                        ).flatten().astype(np.float32)

                        per_student = {}

                        for row in templates:
                            saved = np.asarray(
                                row["embedding"],
                                dtype=np.float32
                            )

                            score = float(
                                recognizer.match(
                                    embedding.reshape(1, -1),
                                    saved.reshape(1, -1),
                                    cv2.FaceRecognizerSF_FR_COSINE
                                )
                            )

                            sid = row["student_id"]

                            if score > per_student.get(sid, -1.0):
                                per_student[sid] = score

                        ranked = sorted(
                            per_student.items(),
                            key=lambda item: item[1],
                            reverse=True
                        )

                        if not ranked:
                            results.append({
                                "status": "unknown",
                                "bbox": bbox
                            })
                            continue

                        best_id, best_score = ranked[0]

                        second_score = (
                            ranked[1][1] if len(ranked) > 1 else -1.0
                        )

                        if best_score < 0.363:
                            results.append({
                                "status": "unknown",
                                "score": round(best_score, 3),
                                "bbox": bbox
                            })
                            continue

                        if (
                            second_score >= 0
                            and best_score - second_score < 0.05
                        ):
                            results.append({
                                "status": "uncertain",
                                "score": round(best_score, 3),
                                "bbox": bbox
                            })
                            continue

                        student_name = next(
                            (
                                r["name"]
                                for r in templates
                                if r["student_id"] == best_id
                            ),
                            best_id
                        )

                        if best_id in claimed_this_frame:
                            results.append({
                                "status": "duplicate_face",
                                "student_id": best_id,
                                "name": student_name,
                                "bbox": bbox
                            })
                            continue

                        claimed_this_frame.add(best_id)

                        if attendance_status.get(best_id) == "Present":
                            results.append({
                                "status": "already_marked",
                                "student_id": best_id,
                                "name": student_name,
                                "score": round(best_score, 3),
                                "bbox": bbox
                            })
                            continue

                        if attendance_status.get(best_id) == "Absent":
                            results.append({
                                "status": "already_absent",
                                "student_id": best_id,
                                "name": student_name,
                                "score": round(best_score, 3),
                                "bbox": bbox
                            })
                            continue

                        cur.execute("""
                            INSERT INTO attendance_records
                                (session_id, student_id, status)
                            VALUES (%s, %s, 'Present')
                            ON CONFLICT (session_id, student_id)
                            DO NOTHING
                        """, (session_id, best_id))

                        if cur.rowcount == 1:
                            attendance_status[best_id] = "Present"

                            results.append({
                                "status": "present",
                                "student_id": best_id,
                                "name": student_name,
                                "score": round(best_score, 3),
                                "bbox": bbox
                            })
                        else:
                            results.append({
                                "status": "already_marked",
                                "student_id": best_id,
                                "name": student_name,
                                "score": round(best_score, 3),
                                "bbox": bbox
                            })

                    except (cv2.error, ValueError):
                        results.append({
                            "status": "face_processing_error",
                            "bbox": bbox
                        })



            # Count only students from this session's branch and year.
            cur.execute("""
                SELECT COUNT(*) AS total
                FROM students
                WHERE
                    COALESCE(NULLIF(TRIM(branch), ''), TRIM(department))=%s
                    AND TRIM(study_year)=%s
            """, (branch, study_year))

            total_students = int(cur.fetchone()["total"])

            cur.execute("""
                SELECT COUNT(*) AS present
                FROM attendance_records a
                JOIN students s ON s.student_id=a.student_id
                WHERE
                    a.session_id=%s
                    AND a.status='Present'
                    AND COALESCE(NULLIF(TRIM(s.branch), ''), TRIM(s.department))=%s
                    AND TRIM(s.study_year)=%s
            """, (session_id, branch, study_year))

            present_students = int(cur.fetchone()["present"])

            remaining_students = max(
                0, total_students - present_students
            )

    return {
        "status": "ok",
        "branch": branch,
        "study_year": study_year,
        "detected_faces": detected_count,
        "results": results,
        "total_students": total_students,
        "present_students": present_students,
        "remaining_students": remaining_students
    }


# =========================================================
# TEACHER: RECOGNITION API
# =========================================================

@app.post("/teacher/sessions/<int:session_id>/recognize")
@roles_required("teacher")
def recognize_student(session_id):
    file = request.files.get("image")

    if not file:
        return json_error("Camera image is required.")

    try:
        result = recognise_and_mark(
            session_id,
            file.read(),
            int(request.user["sub"])
        )

        if result.get("status") == "error":
            return jsonify(result), 404

        return jsonify(result)

    except (ValueError, RuntimeError) as exc:
        return json_error(exc)


# =========================================================
# TEACHER: ATTENDANCE VIEW
# =========================================================

@app.get("/teacher/sessions/<int:session_id>/attendance")
@roles_required("teacher")
def session_attendance(session_id):
    with db() as conn:
        with conn.cursor() as cur:

            session = get_teacher_session(
                cur,
                session_id,
                int(request.user["sub"])
            )

            if not session:
                return json_error("Session not found.", 404)

            branch = session["branch"]
            study_year = session["study_year"]

            cur.execute("""
                SELECT
                    s.student_id,
                    s.name,
                    COALESCE(a.status, 'Absent') AS status,
                    a.marked_at
                FROM students s
                LEFT JOIN attendance_records a
                    ON a.student_id=s.student_id
                    AND a.session_id=%s
                WHERE
                    COALESCE(NULLIF(TRIM(s.branch), ''), TRIM(s.department))=%s
                    AND TRIM(s.study_year)=%s
                ORDER BY s.name
            """, (session_id, branch, study_year))

            rows = cur.fetchall()

    for row in rows:
        if row.get("marked_at"):
            row["marked_at"] = row["marked_at"].isoformat()

    return jsonify(
        branch=branch,
        study_year=study_year,
        attendance=rows
    )


# =========================================================
# TEACHER: MARK REMAINING STUDENTS ABSENT
# =========================================================

@app.post("/teacher/sessions/<int:session_id>/mark-remaining-absent")
@roles_required("teacher")
def mark_remaining_absent(session_id):
    with db() as conn:
        with conn.cursor() as cur:

            session = get_teacher_session(
                cur,
                session_id,
                int(request.user["sub"])
            )

            if not session:
                return json_error("Session not found.", 404)

            branch = session["branch"]
            study_year = session["study_year"]

            cur.execute("""
                INSERT INTO attendance_records
                    (session_id, student_id, status)
                SELECT
                    %s,
                    s.student_id,
                    'Absent'
                FROM students s
                WHERE
                    COALESCE(NULLIF(TRIM(s.branch), ''), TRIM(s.department))=%s
                    AND TRIM(s.study_year)=%s
                ON CONFLICT (session_id, student_id)
                DO NOTHING
            """, (session_id, branch, study_year))

            count = cur.rowcount

    return jsonify(
        message="Remaining students marked absent.",
        inserted=count,
        branch=branch,
        study_year=study_year
    )


# =========================================================
# TEACHER: EXCEL EXPORT
# =========================================================

@app.get("/teacher/sessions/<int:session_id>/export")
@roles_required("teacher")
def export_session(session_id):
    with db() as conn:
        with conn.cursor() as cur:

            session = get_teacher_session(
                cur,
                session_id,
                int(request.user["sub"])
            )

            if not session:
                return json_error("Session not found.", 404)

            branch = session["branch"]
            study_year = session["study_year"]

            cur.execute("""
                SELECT
                    s.student_id,
                    s.name,
                    COALESCE(a.status, 'Absent') AS status
                FROM students s
                LEFT JOIN attendance_records a
                    ON a.student_id=s.student_id
                    AND a.session_id=%s
                WHERE
                    COALESCE(NULLIF(TRIM(s.branch), ''), TRIM(s.department))=%s
                    AND TRIM(s.study_year)=%s
                ORDER BY s.name
            """, (session_id, branch, study_year))

            rows = cur.fetchall()

    wb = Workbook()
    ws = wb.active
    ws.title = "Attendance"

    ws.append([
        "Student ID",
        "Student Name",
        "Branch",
        "Year",
        "Status"
    ])

    for row in rows:
        ws.append([
            row["student_id"],
            row["name"],
            branch,
            study_year,
            row["status"]
        ])

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    safe_subject = "".join(
        c for c in session["subject"]
        if c.isalnum() or c in "-_ "
    ).strip().replace(" ", "_")

    filename = (
        f"{safe_subject}_{branch}_{study_year}_"
        f"{session['session_date']}.xlsx"
    )

    return send_file(
        output,
        as_attachment=True,
        download_name=filename,
        mimetype=(
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet"
        )
    )


# =========================================================
# PARENT: ATTENDANCE SUMMARY
# =========================================================

@app.get("/parent/summary")
@roles_required("parent")
def parent_summary():
    with db() as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT
                    s.student_id,
                    s.name,
                    s.department,
                    COALESCE(NULLIF(s.branch, ''), s.department) AS branch,
                    s.study_year,
                    s.section,
                    COUNT(DISTINCT cs.id) AS total,
                    COUNT(a.id) FILTER (
                        WHERE a.status='Present'
                    ) AS present,
                    COUNT(a.id) FILTER (
                        WHERE a.status='Absent'
                    ) AS absent
                FROM students s
                LEFT JOIN class_sessions cs
                    ON cs.branch=COALESCE(NULLIF(s.branch, ''), s.department)
                    AND cs.study_year=s.study_year
                LEFT JOIN attendance_records a
                    ON a.session_id=cs.id
                    AND a.student_id=s.student_id
                WHERE s.parent_id=%s
                GROUP BY
                    s.student_id,
                    s.name,
                    s.department,
                    s.branch,
                    s.study_year,
                    s.section
                ORDER BY s.name
            """, (int(request.user["sub"]),))

            rows = cur.fetchall()

    result = []

    for r in rows:
        total = int(r["total"] or 0)
        present = int(r["present"] or 0)

        result.append({
            **r,
            "total": total,
            "present": present,
            "absent": max(0, total - present),
            "percentage": round(
                present * 100 / total, 2
            ) if total else 0
        })

    return jsonify(students=result)


# =========================================================
# PARENT: MONTHLY ATTENDANCE
# =========================================================

@app.get("/parent/students/<student_id>/monthly")
@roles_required("parent")
def parent_monthly(student_id):
    month = (
        request.args.get("month")
        or date.today().strftime("%Y-%m")
    )

    try:
        start = datetime.strptime(
            month + "-01",
            "%Y-%m-%d"
        ).date()
    except ValueError:
        return json_error("Month must be in YYYY-MM format.")

    end = (
        start.replace(day=28) + timedelta(days=4)
    ).replace(day=1)

    with db() as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT
                    student_id,
                    COALESCE(NULLIF(branch, ''), department) AS branch,
                    study_year
                FROM students
                WHERE student_id=%s AND parent_id=%s
            """, (
                student_id,
                int(request.user["sub"])
            ))

            student = cur.fetchone()

            if not student:
                return json_error(
                    "Student not found for this parent account.",
                    404
                )

            cur.execute("""
                SELECT
                    cs.subject,
                    COUNT(cs.id) AS total,
                    COUNT(a.id) FILTER (
                        WHERE a.status='Present'
                    ) AS present,
                    (
                        COUNT(cs.id) -
                        COUNT(a.id) FILTER (
                            WHERE a.status='Present'
                        )
                    ) AS absent
                FROM class_sessions cs
                LEFT JOIN attendance_records a
                    ON a.session_id=cs.id
                    AND a.student_id=%s
                WHERE
                    cs.session_date >= %s
                    AND cs.session_date < %s
                    AND cs.branch=%s
                    AND cs.study_year=%s
                GROUP BY cs.subject
                ORDER BY cs.subject
            """, (
                student_id,
                start,
                end,
                student["branch"],
                student["study_year"]
            ))

            subjects = cur.fetchall()

    total = sum(int(x["total"] or 0) for x in subjects)
    present = sum(int(x["present"] or 0) for x in subjects)

    return jsonify(
        month=month,
        student_id=student_id,
        total=total,
        present=present,
        absent=total - present,
        percentage=round(
            present * 100 / total, 2
        ) if total else 0,
        subjects=subjects
    )


# =========================================================
# MONTHLY PARENT SMS
# =========================================================

def monthly_sms_for_parent(parent, student, month_key, rows):
    total = sum(int(x["total"] or 0) for x in rows)
    present = sum(int(x["present"] or 0) for x in rows)
    absent = total - present

    pct = present * 100 / total if total else 0

    subject_lines = []

    for r in rows:
        sub_total = int(r["total"] or 0)
        sub_present = int(r["present"] or 0)

        sub_pct = (
            sub_present * 100 / sub_total
            if sub_total else 0
        )

        subject_lines.append(
            f"{r['subject']}: "
            f"{sub_present}/{sub_total} "
            f"({sub_pct:.1f}%)"
        )

    status = (
        "WARNING: attendance is below 70%. Please contact the teacher."
        if pct < 70
        else "Attendance is at or above 70%."
    )

    body = (
        f"Monthly attendance - {month_key}\n"
        f"Student: {student['name']} ({student['student_id']})\n"
        f"Total classes: {total}; "
        f"Present: {present}; "
        f"Absent: {absent}; "
        f"Attendance: {pct:.1f}%.\n"
        f"{status}\n"
        f"Subject-wise: "
        + (
            "; ".join(subject_lines)
            if subject_lines
            else "No classes recorded."
        )
    )

    return body


# =========================================================
# MONTHLY NOTIFICATION CRON
# =========================================================

@app.get("/api/cron/monthly-notifications")
def monthly_notifications():
    expected = os.getenv("CRON_SECRET", "")
    auth = request.headers.get("Authorization", "")

    if not expected or not secrets.compare_digest(
        auth,
        "Bearer " + expected
    ):
        return json_error("Not authorised.", 401)

    now = datetime.now(ZoneInfo("Asia/Kolkata"))

    if now.day != 1:
        return jsonify(
            message=(
                "No action: monthly report runs "
                "on the first day of each month (India time)."
            )
        )

    first_this_month = now.date().replace(day=1)
    last_prev_month = first_this_month - timedelta(days=1)
    month_start = last_prev_month.replace(day=1)
    month_key = month_start.strftime("%Y-%m")

    try:
        from twilio.rest import Client

        sid = os.getenv("TWILIO_ACCOUNT_SID", "")
        token = os.getenv("TWILIO_AUTH_TOKEN", "")
        sender = os.getenv("TWILIO_PHONE_NUMBER", "")

        if not all([sid, token, sender]):
            return json_error(
                "Twilio environment variables are not configured.",
                503
            )

        client = Client(sid, token)

        sent = 0
        skipped = 0

        with db() as conn:
            with conn.cursor() as cur:

                cur.execute("""
                    SELECT
                        s.student_id,
                        s.name,
                        COALESCE(NULLIF(s.branch, ''), s.department) AS branch,
                        s.study_year,
                        p.id AS parent_id,
                        p.name AS parent_name,
                        p.mobile
                    FROM students s
                    JOIN parents p ON p.id=s.parent_id
                    ORDER BY p.id, s.name
                """)

                pairs = cur.fetchall()

                for pair in pairs:
                    cur.execute("""
                        SELECT 1
                        FROM monthly_notifications
                        WHERE parent_id=%s
                          AND student_id=%s
                          AND month_key=%s
                    """, (
                        pair["parent_id"],
                        pair["student_id"],
                        month_key
                    ))

                    if cur.fetchone():
                        skipped += 1
                        continue

                    cur.execute("""
                        SELECT
                            cs.subject,
                            COUNT(cs.id) AS total,
                            COUNT(a.id) FILTER (
                                WHERE a.status='Present'
                            ) AS present
                        FROM class_sessions cs
                        LEFT JOIN attendance_records a
                            ON a.session_id=cs.id
                            AND a.student_id=%s
                        WHERE
                            cs.session_date >= %s
                            AND cs.session_date < %s
                            AND cs.branch=%s
                            AND cs.study_year=%s
                        GROUP BY cs.subject
                        ORDER BY cs.subject
                    """, (
                        pair["student_id"],
                        month_start,
                        first_this_month,
                        pair["branch"],
                        pair["study_year"]
                    ))

                    rows = cur.fetchall()

                    body = monthly_sms_for_parent(
                        pair,
                        pair,
                        month_key,
                        rows
                    )

                    client.messages.create(
                        body=body,
                        from_=sender,
                        to=pair["mobile"]
                    )

                    cur.execute("""
                        INSERT INTO monthly_notifications
                            (parent_id, student_id, month_key)
                        VALUES (%s, %s, %s)
                        ON CONFLICT DO NOTHING
                    """, (
                        pair["parent_id"],
                        pair["student_id"],
                        month_key
                    ))

                    sent += 1

        return jsonify(
            message="Monthly messages processed.",
            month=month_key,
            sent=sent,
            already_sent=skipped
        )

    except Exception as exc:
        app.logger.exception("Monthly notification failed")

        return json_error(
            f"Monthly notification failed: {exc}",
            500
        )

# =========================================================
# MANAGEMENT: DELETE PARENT ACCOUNT SAFELY
# =========================================================

@app.delete("/management/parents/<int:parent_id>")
@roles_required("management")
def delete_parent(parent_id):
    with db() as conn:
        with conn.cursor() as cur:

            cur.execute(
                "SELECT id FROM parents WHERE id=%s FOR UPDATE",
                (parent_id,)
            )

            if not cur.fetchone():
                return json_error("Parent not found.", 404)

            # Preserve student accounts and their attendance history.
            cur.execute("""
                UPDATE students
                SET parent_id=NULL
                WHERE parent_id=%s
            """, (parent_id,))

            # Remove notification references before deleting the parent.
            cur.execute("""
                DELETE FROM monthly_notifications
                WHERE parent_id=%s
            """, (parent_id,))

            cur.execute("""
                DELETE FROM parents
                WHERE id=%s
            """, (parent_id,))

    return jsonify(
        message="Parent account deleted. Student and attendance records preserved."
    )


# =========================================================
# MANAGEMENT: STUDENT ATTENDANCE HISTORY
# =========================================================

@app.get("/management/students/<student_id>/attendance")
@roles_required("management")
def management_student_attendance(student_id):
    with db() as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT
                    student_id,
                    name,
                    COALESCE(NULLIF(branch, ''), department) AS branch,
                    study_year
                FROM students
                WHERE student_id=%s
            """, (student_id,))

            student = cur.fetchone()

            if not student:
                return json_error("Student not found.", 404)

            cur.execute("""
                SELECT
                    cs.session_date,
                    cs.subject,
                    COALESCE(a.status, 'Absent') AS status
                FROM class_sessions cs
                LEFT JOIN attendance_records a
                    ON a.session_id=cs.id
                    AND a.student_id=%s
                WHERE
                    cs.branch=%s
                    AND cs.study_year=%s
                    AND cs.session_date <= CURRENT_DATE
                ORDER BY cs.session_date DESC, cs.id DESC
            """, (
                student_id,
                student["branch"],
                student["study_year"]
            ))

            records = cur.fetchall()

    for row in records:
        row["session_date"] = str(row["session_date"])

    total = len(records)
    present = sum(1 for row in records if row["status"] == "Present")
    absent = total - present

    return jsonify(
        student=student,
        records=records,
        total=total,
        present=present,
        absent=absent,
        percentage=round(present * 100 / total, 2) if total else 0
    )


# =========================================================
# MANAGEMENT: ATTENDANCE REPORT
# =========================================================

def management_report_filters():
    start_date = request.args.get("start_date")
    end_date = request.args.get("end_date")
    branch = request.args.get("branch")
    study_year = request.args.get("study_year")

    try:
        if start_date:
            start_date = datetime.strptime(
                start_date, "%Y-%m-%d"
            ).date()

        if end_date:
            end_date = datetime.strptime(
                end_date, "%Y-%m-%d"
            ).date()

    except ValueError:
        raise ValueError("Dates must use YYYY-MM-DD format.")

    if start_date and end_date and start_date > end_date:
        raise ValueError("From Date cannot be after To Date.")

    return start_date, end_date, branch, study_year


def get_management_attendance_rows(cur, start_date, end_date, branch, study_year):
    conditions = ["cs.session_date <= CURRENT_DATE"]
    params = []

    if start_date:
        conditions.append("cs.session_date >= %s")
        params.append(start_date)

    if end_date:
        conditions.append("cs.session_date <= %s")
        params.append(end_date)

    if branch:
        conditions.append("COALESCE(NULLIF(TRIM(s.branch), ''), TRIM(s.department)) = %s")
        params.append(branch)

    if study_year:
        conditions.append("TRIM(s.study_year) = %s")
        params.append(study_year)

    where_clause = " AND ".join(conditions)

    cur.execute(f"""
        SELECT
            s.student_id,
            s.name,
            COALESCE(NULLIF(TRIM(s.branch), ''), TRIM(s.department)) AS branch,
            s.study_year,
            COUNT(DISTINCT cs.id) AS total,
            COUNT(DISTINCT cs.id) FILTER (
                WHERE a.status='Present'
            ) AS present,
            COUNT(DISTINCT cs.id) FILTER (
                WHERE a.status='Absent' OR a.id IS NULL
            ) AS absent
        FROM students s
        JOIN class_sessions cs
            ON cs.branch=COALESCE(NULLIF(TRIM(s.branch), ''), TRIM(s.department))
            AND cs.study_year=s.study_year
        LEFT JOIN attendance_records a
            ON a.session_id=cs.id
            AND a.student_id=s.student_id
        WHERE {where_clause}
        GROUP BY
            s.student_id,
            s.name,
            s.branch,
            s.department,
            s.study_year
        ORDER BY branch, s.study_year, s.name
    """, params)

    rows = cur.fetchall()

    result = []

    for row in rows:
        total = int(row["total"] or 0)
        present = int(row["present"] or 0)
        absent = int(row["absent"] or 0)

        result.append({
            **row,
            "total": total,
            "present": present,
            "absent": absent,
            "percentage": round(
                present * 100 / total, 2
            ) if total else 0
        })

    return result


@app.get("/management/reports/attendance")
@roles_required("management")
def management_attendance_report():
    try:
        filters = management_report_filters()

        with db() as conn:
            with conn.cursor() as cur:
                rows = get_management_attendance_rows(cur, *filters)

                cur.execute("""
                    SELECT COUNT(*) AS total
                    FROM class_sessions
                    WHERE session_date <= CURRENT_DATE
                """)

                total_sessions = int(cur.fetchone()["total"])

        return jsonify(
            records=rows,
            total_students=len(rows),
            total_sessions=total_sessions
        )

    except ValueError as exc:
        return json_error(exc)


# =========================================================
# MANAGEMENT: ATTENDANCE EXCEL EXPORT
# =========================================================

@app.get("/management/reports/attendance/export")
@roles_required("management")
def management_attendance_export():
    try:
        filters = management_report_filters()

        with db() as conn:
            with conn.cursor() as cur:
                rows = get_management_attendance_rows(cur, *filters)

        wb = Workbook()
        ws = wb.active
        ws.title = "Attendance Summary"

        ws.append([
            "Student ID",
            "Student Name",
            "Branch",
            "Year",
            "Total Classes",
            "Present",
            "Absent",
            "Attendance Percentage"
        ])

        for row in rows:
            ws.append([
                row["student_id"],
                row["name"],
                row["branch"],
                row["study_year"],
                row["total"],
                row["present"],
                row["absent"],
                row["percentage"]
            ])

        output = io.BytesIO()
        wb.save(output)
        output.seek(0)

        return send_file(
            output,
            as_attachment=True,
            download_name="attendance_report.xlsx",
            mimetype=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            )
        )

    except ValueError as exc:
        return json_error(exc)


# =========================================================
# MANAGEMENT: BRANCH AND YEAR REPORT
# =========================================================

@app.get("/management/reports/branch-year")
@roles_required("management")
def management_branch_year_report():
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    COALESCE(NULLIF(TRIM(s.branch), ''), TRIM(s.department)) AS branch,
                    s.study_year,
                    COUNT(DISTINCT s.student_id) AS students,
                    COUNT(DISTINCT cs.id) AS total_sessions,
                    COUNT(a.id) FILTER (
                        WHERE a.status='Present'
                    ) AS present,
                    COUNT(a.id) FILTER (
                        WHERE a.status='Absent'
                    ) AS absent
                FROM students s
                LEFT JOIN class_sessions cs
                    ON cs.branch=COALESCE(NULLIF(TRIM(s.branch), ''), TRIM(s.department))
                    AND cs.study_year=s.study_year
                    AND cs.session_date <= CURRENT_DATE
                LEFT JOIN attendance_records a
                    ON a.session_id=cs.id
                    AND a.student_id=s.student_id
                GROUP BY
                    COALESCE(NULLIF(TRIM(s.branch), ''), TRIM(s.department)),
                    s.study_year
                ORDER BY branch, s.study_year
            """)

            rows = cur.fetchall()

    result = []

    for row in rows:
        students = int(row["students"] or 0)
        total_sessions = int(row["total_sessions"] or 0)
        present = int(row["present"] or 0)
        absent = int(row["absent"] or 0)

        possible = students * total_sessions

        result.append({
            **row,
            "students": students,
            "total_sessions": total_sessions,
            "present": present,
            "absent": absent,
            "percentage": round(
                present * 100 / possible, 2
            ) if possible else 0
        })

    return jsonify(records=result)


# =========================================================
# MANAGEMENT: BRANCH/YEAR EXCEL EXPORT
# =========================================================

@app.get("/management/reports/branch-year/export")
@roles_required("management")
def management_branch_year_export():
    data = management_branch_year_report()

    if isinstance(data, tuple):
        return data

    rows = data.get_json().get("records", [])

    wb = Workbook()
    ws = wb.active
    ws.title = "Branch Year Report"

    ws.append([
        "Branch",
        "Year",
        "Students",
        "Total Sessions",
        "Present Records",
        "Absent Records",
        "Attendance Percentage"
    ])

    for row in rows:
        ws.append([
            row["branch"],
            row["study_year"],
            row["students"],
            row["total_sessions"],
            row["present"],
            row["absent"],
            row["percentage"]
        ])

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    return send_file(
        output,
        as_attachment=True,
        download_name="branch_year_report.xlsx",
        mimetype=(
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet"
        )
    )


# =========================================================
# MANAGEMENT: THREE CONSECUTIVE SCHEDULED CLASS-DAY ABSENCES
# =========================================================

@app.get("/management/absence-alerts")
@roles_required("management")
def management_absence_alerts():
    with db() as conn:
        with conn.cursor() as cur:

            cur.execute("""
                WITH recent_class_days AS (
                    SELECT DISTINCT
                        branch,
                        study_year,
                        session_date
                    FROM class_sessions
                    WHERE session_date <= CURRENT_DATE
                    ORDER BY branch, study_year, session_date DESC
                ),
                ranked_days AS (
                    SELECT
                        branch,
                        study_year,
                        session_date,
                        ROW_NUMBER() OVER (
                            PARTITION BY branch, study_year
                            ORDER BY session_date DESC
                        ) AS day_rank
                    FROM recent_class_days
                ),
                last_three AS (
                    SELECT branch, study_year, session_date
                    FROM ranked_days
                    WHERE day_rank <= 3
                )
                SELECT
                    s.student_id,
                    s.name,
                    COALESCE(NULLIF(TRIM(s.branch), ''), TRIM(s.department)) AS branch,
                    s.study_year,
                    p.name AS parent_name,
                    p.mobile AS parent_mobile,
                    ARRAY_AGG(
                        TO_CHAR(d.session_date, 'YYYY-MM-DD')
                        ORDER BY d.session_date
                    ) AS missed_dates
                FROM students s
                JOIN last_three d
                    ON d.branch=COALESCE(NULLIF(TRIM(s.branch), ''), TRIM(s.department))
                    AND d.study_year=s.study_year
                LEFT JOIN class_sessions cs
                    ON cs.branch=d.branch
                    AND cs.study_year=d.study_year
                    AND cs.session_date=d.session_date
                LEFT JOIN attendance_records a
                    ON a.session_id=cs.id
                    AND a.student_id=s.student_id
                LEFT JOIN parents p ON p.id=s.parent_id
                GROUP BY
                    s.student_id,
                    s.name,
                    s.branch,
                    s.department,
                    s.study_year,
                    p.name,
                    p.mobile
                HAVING
                    COUNT(DISTINCT d.session_date)=3
                    AND COUNT(DISTINCT d.session_date) FILTER (
                        WHERE a.status='Present'
                    )=0
                ORDER BY branch, s.study_year, s.name
            """)

            rows = cur.fetchall()

    result = []

    for row in rows:
        result.append({
            **row,
            "missed_dates": list(row["missed_dates"] or [])
        })

    return jsonify(alerts=result)


# =========================================================
# START APPLICATION
# =========================================================

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "5000")),
        debug=False
    )
