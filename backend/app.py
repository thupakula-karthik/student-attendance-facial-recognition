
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


# ---------------------------------------------------------
# DATABASE
# ---------------------------------------------------------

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

            CREATE INDEX IF NOT EXISTS idx_sessions_date
            ON class_sessions(session_date);

            CREATE INDEX IF NOT EXISTS idx_attendance_student
            ON attendance_records(student_id);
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


# ---------------------------------------------------------
# AUTHENTICATION
# ---------------------------------------------------------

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
                return json_error(
                    "Current password is incorrect.",
                    401
                )

            cur.execute(
                f"UPDATE {table} SET password_hash=%s WHERE id=%s",
                (
                    generate_password_hash(new),
                    int(user["sub"])
                )
            )

    return jsonify(message="Password updated successfully.")


# ---------------------------------------------------------
# FACIAL RECOGNITION MODELS
# ---------------------------------------------------------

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


# Individual student registration:
# Exactly one face must be visible in each registration image.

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


# ---------------------------------------------------------
# MANAGEMENT PORTAL
# ---------------------------------------------------------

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


@app.get("/management/teachers")
@roles_required("management")
def list_teachers():
    with db() as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT id, name, department, username, active
                FROM teachers
                ORDER BY name
            """)

            return jsonify(teachers=cur.fetchall())


@app.post("/management/teachers")
@roles_required("management")
def create_teacher():
    d = request.get_json(silent=True) or {}

    required = [
        d.get(k)
        for k in ("name", "department", "username", "password")
    ]

    if not all(required) or len(d["password"]) < 8:
        return json_error(
            "Enter name, department, username and a password of at least 8 characters."
        )

    try:
        with db() as conn:
            with conn.cursor() as cur:

                cur.execute("""
                    INSERT INTO teachers
                    (name, department, username, password_hash)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id
                """, (
                    d["name"].strip(),
                    d["department"].strip(),
                    d["username"].strip(),
                    generate_password_hash(d["password"])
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

    with db() as conn:
        with conn.cursor() as cur:

            if d.get("password"):

                if len(d["password"]) < 8:
                    return json_error(
                        "Password must contain at least 8 characters."
                    )

                cur.execute("""
                    UPDATE teachers
                    SET name=COALESCE(%s,name),
                        department=COALESCE(%s,department),
                        active=COALESCE(%s,active),
                        password_hash=%s
                    WHERE id=%s
                """, (
                    d.get("name"),
                    d.get("department"),
                    d.get("active"),
                    generate_password_hash(d["password"]),
                    teacher_id
                ))

            else:

                cur.execute("""
                    UPDATE teachers
                    SET name=COALESCE(%s,name),
                        department=COALESCE(%s,department),
                        active=COALESCE(%s,active)
                    WHERE id=%s
                """, (
                    d.get("name"),
                    d.get("department"),
                    d.get("active"),
                    teacher_id
                ))

            if cur.rowcount == 0:
                return json_error("Teacher not found.", 404)

    return jsonify(message="Teacher updated.")


@app.get("/management/parents")
@roles_required("management")
def list_parents():
    with db() as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT id, name, username, mobile
                FROM parents
                ORDER BY name
            """)

            return jsonify(parents=cur.fetchall())


@app.post("/management/parents")
@roles_required("management")
def create_parent():
    d = request.get_json(silent=True) or {}

    if not all(
        d.get(k)
        for k in ("name", "username", "mobile", "password")
    ) or len(d["password"]) < 8:

        return json_error(
            "Enter all parent details and a password of at least 8 characters."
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
                    d["name"].strip(),
                    d["username"].strip(),
                    d["mobile"].strip(),
                    generate_password_hash(d["password"])
                ))

                pid = cur.fetchone()["id"]

        return jsonify(
            message="Parent account created.",
            id=pid
        ), 201

    except psycopg2.errors.UniqueViolation:
        return json_error(
            "That parent username already exists.",
            409
        )


@app.put("/management/parents/<int:parent_id>")
@roles_required("management")
def update_parent(parent_id):
    d = request.get_json(silent=True) or {}

    with db() as conn:
        with conn.cursor() as cur:

            if d.get("password"):

                if len(d["password"]) < 8:
                    return json_error(
                        "Password must contain at least 8 characters."
                    )

                cur.execute("""
                    UPDATE parents
                    SET name=COALESCE(%s,name),
                        mobile=COALESCE(%s,mobile),
                        password_hash=%s
                    WHERE id=%s
                """, (
                    d.get("name"),
                    d.get("mobile"),
                    generate_password_hash(d["password"]),
                    parent_id
                ))

            else:

                cur.execute("""
                    UPDATE parents
                    SET name=COALESCE(%s,name),
                        mobile=COALESCE(%s,mobile)
                    WHERE id=%s
                """, (
                    d.get("name"),
                    d.get("mobile"),
                    parent_id
                ))

            if cur.rowcount == 0:
                return json_error("Parent not found.", 404)

    return jsonify(message="Parent account updated.")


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
                ORDER BY s.name
            """)

            return jsonify(students=cur.fetchall())


@app.post("/management/students")
@roles_required("management")
def create_student():
    d = request.form

    student_id = (d.get("student_id") or "").strip()
    name = (d.get("name") or "").strip()
    department = (d.get("department") or "").strip()
    parent_id = d.get("parent_id") or None

    files = request.files.getlist("face_images")

    if not all([student_id, name, department]):
        return json_error(
            "Student ID, name and department are required."
        )

    if not files:
        return json_error(
            "Capture at least one face image before registering the student."
        )

    embeddings = []

    try:
        for file in files[:8]:

            if file and file.filename:
                embeddings.append(
                    extract_embedding(file.read())
                )

        if not embeddings:
            return json_error(
                "No valid face samples were received."
            )

        with db() as conn:
            with conn.cursor() as cur:

                cur.execute("""
                    INSERT INTO students
                    (student_id, name, department, parent_id)
                    VALUES (%s, %s, %s, %s)
                """, (
                    student_id,
                    name,
                    department,
                    int(parent_id) if parent_id else None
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
            message=f"Student registered with {len(embeddings)} face sample(s)."
        ), 201

    except ValueError as exc:
        return json_error(exc)

    except psycopg2.errors.UniqueViolation:
        return json_error(
            "Student ID already exists.",
            409
        )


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
        message="Student and associated face templates deleted."
    )


# ---------------------------------------------------------
# TEACHER: CLASS SESSIONS
# ---------------------------------------------------------

@app.get("/teacher/sessions")
@roles_required("teacher")
def teacher_sessions():
    with db() as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT id, subject, session_date, session_time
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

    if not all(
        d.get(k)
        for k in ("subject", "session_date", "session_time")
    ):
        return json_error(
            "Subject, date and time are required."
        )

    with db() as conn:
        with conn.cursor() as cur:

            cur.execute("""
                INSERT INTO class_sessions
                (subject, session_date, session_time, teacher_id)
                VALUES (%s, %s, %s, %s)
                RETURNING id
            """, (
                d["subject"].strip(),
                d["session_date"],
                d["session_time"],
                int(request.user["sub"])
            ))

            sid = cur.fetchone()["id"]

    return jsonify(
        message="Class session created.",
        id=sid
    ), 201


# ---------------------------------------------------------
# MULTI-FACE CLASSROOM RECOGNITION
# ---------------------------------------------------------

def recognise_and_mark(session_id, image_bytes, teacher_id):

    detector, recognizer = face_models()

    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    image = cv2.imdecode(arr, cv2.IMREAD_COLOR)

    if image is None:
        raise ValueError(
            "The camera image could not be read."
        )

    height, width = image.shape[:2]

    detector.setInputSize((width, height))

    # Detect all faces in the classroom image.
    _, faces = detector.detect(image)

    results = []
    detected_count = 0

    with db() as conn:
        with conn.cursor() as cur:

            # Confirm that the session belongs to this teacher.
            cur.execute("""
                SELECT id
                FROM class_sessions
                WHERE id=%s AND teacher_id=%s
            """, (
                session_id,
                teacher_id
            ))

            if not cur.fetchone():
                return {
                    "status": "error",
                    "message": "Class session not found."
                }

            # Load all registered student face templates.
            cur.execute("""
                SELECT
                    f.student_id,
                    f.embedding,
                    s.name
                FROM face_templates f
                JOIN students s
                    ON s.student_id=f.student_id
            """)

            templates = cur.fetchall()

            # Get existing attendance records.
            # This protects both Present and Absent records.
            cur.execute("""
                SELECT student_id, status
                FROM attendance_records
                WHERE session_id=%s
            """, (session_id,))

            attendance_status = {
                r["student_id"]: r["status"]
                for r in cur.fetchall()
            }

            # Avoid assigning the same student to multiple faces
            # in the same camera frame.
            claimed_this_frame = set()

            if faces is not None:

                detected_count = len(faces)

                for face in faces:

                    try:

                        aligned = recognizer.alignCrop(
                            image,
                            face
                        )

                        embedding = recognizer.feature(
                            aligned
                        ).flatten().astype(np.float32)

                        # Find the best score for each student.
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
                                "status": "unknown"
                            })

                            continue

                        best_id, best_score = ranked[0]

                        second_score = (
                            ranked[1][1]
                            if len(ranked) > 1
                            else -1.0
                        )

                        # Reject unknown faces.
                        if best_score < 0.363:

                            results.append({
                                "status": "unknown",
                                "score": round(best_score, 3)
                            })

                            continue

                        # Reject uncertain matches.
                        if (
                            second_score >= 0
                            and best_score - second_score < 0.05
                        ):

                            results.append({
                                "status": "uncertain",
                                "score": round(best_score, 3)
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

                        # Same student should not be assigned
                        # to multiple faces in one frame.
                        if best_id in claimed_this_frame:

                            results.append({
                                "status": "duplicate_face",
                                "student_id": best_id,
                                "name": student_name
                            })

                            continue

                        claimed_this_frame.add(best_id)

                        # If already Present, do not insert again.
                        if attendance_status.get(best_id) == "Present":

                            results.append({
                                "status": "already_marked",
                                "student_id": best_id,
                                "name": student_name,
                                "score": round(best_score, 3)
                            })

                            continue

                        # If already Absent, do not overwrite it.
                        # This happens if the teacher already clicked
                        # Mark Remaining Students Absent.
                        if attendance_status.get(best_id) == "Absent":

                            results.append({
                                "status": "already_absent",
                                "student_id": best_id,
                                "name": student_name,
                                "score": round(best_score, 3)
                            })

                            continue

                        # Insert Present only if no record exists.
                        cur.execute("""
                            INSERT INTO attendance_records
                                (session_id, student_id, status)
                            VALUES (%s, %s, 'Present')
                            ON CONFLICT (session_id, student_id)
                            DO NOTHING
                        """, (
                            session_id,
                            best_id
                        ))

                        if cur.rowcount == 1:

                            attendance_status[best_id] = "Present"

                            results.append({
                                "status": "present",
                                "student_id": best_id,
                                "name": student_name,
                                "score": round(best_score, 3)
                            })

                        else:

                            results.append({
                                "status": "already_marked",
                                "student_id": best_id,
                                "name": student_name,
                                "score": round(best_score, 3)
                            })

                    except (cv2.error, ValueError):

                        results.append({
                            "status": "face_processing_error"
                        })

                        continue

            # Count all registered students.
            cur.execute("""
                SELECT COUNT(*) AS total
                FROM students
            """)

            total_students = int(
                cur.fetchone()["total"]
            )

            # Count students marked Present for this session.
            cur.execute("""
                SELECT COUNT(*) AS present
                FROM attendance_records
                WHERE session_id=%s
                  AND status='Present'
            """, (session_id,))

            present_students = int(
                cur.fetchone()["present"]
            )

            remaining_students = max(
                0,
                total_students - present_students
            )

    return {
        "status": "ok",
        "detected_faces": detected_count,
        "results": results,
        "total_students": total_students,
        "present_students": present_students,
        "remaining_students": remaining_students
    }


# ---------------------------------------------------------
# TEACHER: RECOGNITION API
# ---------------------------------------------------------

@app.post("/teacher/sessions/<int:session_id>/recognize")
@roles_required("teacher")
def recognize_student(session_id):

    file = request.files.get("image")

    if not file:
        return json_error(
            "Camera image is required."
        )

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


# ---------------------------------------------------------
# TEACHER: ATTENDANCE VIEW
# ---------------------------------------------------------

@app.get("/teacher/sessions/<int:session_id>/attendance")
@roles_required("teacher")
def session_attendance(session_id):

    with db() as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT id
                FROM class_sessions
                WHERE id=%s AND teacher_id=%s
            """, (
                session_id,
                int(request.user["sub"])
            ))

            if not cur.fetchone():
                return json_error(
                    "Session not found.",
                    404
                )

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
                ORDER BY s.name
            """, (session_id,))

            rows = cur.fetchall()

    for row in rows:

        if row.get("marked_at"):
            row["marked_at"] = row["marked_at"].isoformat()

    return jsonify(attendance=rows)


# ---------------------------------------------------------
# TEACHER: MARK REMAINING STUDENTS ABSENT
# ---------------------------------------------------------

@app.post("/teacher/sessions/<int:session_id>/mark-remaining-absent")
@roles_required("teacher")
def mark_remaining_absent(session_id):

    with db() as conn:
        with conn.cursor() as cur:

            # Verify teacher owns this session.
            cur.execute("""
                SELECT id
                FROM class_sessions
                WHERE id=%s AND teacher_id=%s
            """, (
                session_id,
                int(request.user["sub"])
            ))

            if not cur.fetchone():
                return json_error(
                    "Session not found.",
                    404
                )

            # Insert Absent only for students who do not
            # already have a Present or Absent record.
            cur.execute("""
                INSERT INTO attendance_records
                    (session_id, student_id, status)
                SELECT
                    %s,
                    s.student_id,
                    'Absent'
                FROM students s
                ON CONFLICT (session_id, student_id)
                DO NOTHING
            """, (session_id,))

            count = cur.rowcount

    return jsonify(
        message="Remaining students marked absent.",
        inserted=count
    )


# ---------------------------------------------------------
# TEACHER: EXCEL EXPORT
# ---------------------------------------------------------

@app.get("/teacher/sessions/<int:session_id>/export")
@roles_required("teacher")
def export_session(session_id):

    with db() as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT subject, session_date
                FROM class_sessions
                WHERE id=%s AND teacher_id=%s
            """, (
                session_id,
                int(request.user["sub"])
            ))

            sess = cur.fetchone()

            if not sess:
                return json_error(
                    "Session not found.",
                    404
                )

            cur.execute("""
                SELECT
                    s.student_id,
                    s.name,
                    COALESCE(a.status, 'Absent') AS status
                FROM students s
                LEFT JOIN attendance_records a
                    ON a.student_id=s.student_id
                    AND a.session_id=%s
                ORDER BY s.name
            """, (session_id,))

            rows = cur.fetchall()

    wb = Workbook()
    ws = wb.active
    ws.title = "Attendance"

    ws.append([
        "Student ID",
        "Student Name",
        "Status"
    ])

    for row in rows:

        ws.append([
            row["student_id"],
            row["name"],
            row["status"]
        ])

    output = io.BytesIO()

    wb.save(output)
    output.seek(0)

    safe_subject = "".join(
        c
        for c in sess["subject"]
        if c.isalnum() or c in "-_ "
    ).strip().replace(" ", "_")

    filename = (
        f"{safe_subject}_{sess['session_date']}.xlsx"
    )

    return send_file(
        output,
        as_attachment=True,
        download_name=filename,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


# ---------------------------------------------------------
# PARENT: ATTENDANCE SUMMARY
# ---------------------------------------------------------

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
                    COUNT(DISTINCT cs.id) AS total,
                    COUNT(a.id) FILTER (
                        WHERE a.status='Present'
                    ) AS present,
                    COUNT(a.id) FILTER (
                        WHERE a.status='Absent'
                    ) AS absent
                FROM students s
                LEFT JOIN class_sessions cs ON TRUE
                LEFT JOIN attendance_records a
                    ON a.session_id=cs.id
                    AND a.student_id=s.student_id
                WHERE s.parent_id=%s
                GROUP BY
                    s.student_id,
                    s.name,
                    s.department
                ORDER BY s.name
            """, (
                int(request.user["sub"]),
            ))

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
                present * 100 / total,
                2
            ) if total else 0
        })

    return jsonify(students=result)


# ---------------------------------------------------------
# PARENT: MONTHLY ATTENDANCE
# ---------------------------------------------------------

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
        return json_error(
            "Month must be in YYYY-MM format."
        )

    end = (
        start.replace(day=28) + timedelta(days=4)
    ).replace(day=1)

    with db() as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT 1
                FROM students
                WHERE student_id=%s
                  AND parent_id=%s
            """, (
                student_id,
                int(request.user["sub"])
            ))

            if not cur.fetchone():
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
                WHERE cs.session_date >= %s
                  AND cs.session_date < %s
                GROUP BY cs.subject
                ORDER BY cs.subject
            """, (
                student_id,
                start,
                end
            ))

            subjects = cur.fetchall()

    total = sum(
        int(x["total"] or 0)
        for x in subjects
    )

    present = sum(
        int(x["present"] or 0)
        for x in subjects
    )

    return jsonify(
        month=month,
        student_id=student_id,
        total=total,
        present=present,
        absent=total - present,
        percentage=round(
            present * 100 / total,
            2
        ) if total else 0,
        subjects=subjects
    )


# ---------------------------------------------------------
# MONTHLY PARENT SMS
# ---------------------------------------------------------

def monthly_sms_for_parent(parent, student, month_key, rows):

    total = sum(
        int(x["total"] or 0)
        for x in rows
    )

    present = sum(
        int(x["present"] or 0)
        for x in rows
    )

    absent = total - present

    pct = (
        present * 100 / total
        if total else 0
    )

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


# ---------------------------------------------------------
# MONTHLY NOTIFICATION CRON
# ---------------------------------------------------------

@app.get("/api/cron/monthly-notifications")
def monthly_notifications():

    expected = os.getenv("CRON_SECRET", "")
    auth = request.headers.get("Authorization", "")

    if not expected or not secrets.compare_digest(
        auth,
        "Bearer " + expected
    ):
        return json_error(
            "Not authorised.",
            401
        )

    now = datetime.now(
        ZoneInfo("Asia/Kolkata")
    )

    if now.day != 1:
        return jsonify(
            message=(
                "No action: monthly report runs "
                "on the first day of each month (India time)."
            )
        )

    first_this_month = now.date().replace(day=1)

    last_prev_month = (
        first_this_month - timedelta(days=1)
    )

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
                        WHERE cs.session_date >= %s
                          AND cs.session_date < %s
                        GROUP BY cs.subject
                        ORDER BY cs.subject
                    """, (
                        pair["student_id"],
                        month_start,
                        first_this_month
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

        app.logger.exception(
            "Monthly notification failed"
        )

        return json_error(
            f"Monthly notification failed: {exc}",
            500
        )


# ---------------------------------------------------------
# START APPLICATION
# ---------------------------------------------------------

if __name__ == "__main__":

    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "5000")),
        debug=False
    )
