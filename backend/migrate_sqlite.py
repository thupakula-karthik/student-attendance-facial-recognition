"""Optional one-time importer for the previous attendance.db SQLite database.

Run from the backend folder after setting DATABASE_URL and installing requirements.
It imports teachers, students, class sessions and attendance. Parent login credentials
are generated in parent_login_credentials.csv in this folder; keep that file private.
"""
import csv
import os
import re
import secrets
import sqlite3

from werkzeug.security import generate_password_hash
from app import db, ensure_schema

SOURCE = os.getenv("SQLITE_SOURCE", "attendance.db")
if not os.path.exists(SOURCE):
    raise SystemExit(f"SQLite file not found: {SOURCE}. Copy your old attendance.db into backend first.")

ensure_schema()
src = sqlite3.connect(SOURCE)
src.row_factory = sqlite3.Row
credentials = []
with db() as conn:
    with conn.cursor() as cur:
        # Import teacher accounts; old passwords were stored as plain text, so hash them now.
        for row in src.execute("SELECT name,department,username,password FROM teachers"):
            cur.execute("""INSERT INTO teachers(name,department,username,password_hash)
                VALUES(%s,%s,%s,%s) ON CONFLICT(username) DO NOTHING""",
                (row["name"], row["department"], row["username"], generate_password_hash(row["password"])))

        parent_map = {}
        for row in src.execute("SELECT student_id,name,department,parent_name,parent_mobile FROM students"):
            parent_id = None
            mobile = (row["parent_mobile"] or "").strip()
            parent_name = (row["parent_name"] or "Parent").strip() or "Parent"
            if mobile:
                if mobile not in parent_map:
                    suffix = re.sub(r"\D", "", mobile)[-8:] or secrets.token_hex(3)
                    username = "parent_" + suffix
                    temp_password = secrets.token_urlsafe(9)
                    cur.execute("""INSERT INTO parents(name,username,mobile,password_hash)
                        VALUES(%s,%s,%s,%s) ON CONFLICT(username) DO UPDATE SET mobile=EXCLUDED.mobile
                        RETURNING id""", (parent_name, username, mobile, generate_password_hash(temp_password)))
                    parent_id = cur.fetchone()["id"]
                    parent_map[mobile] = parent_id
                    credentials.append([row["student_id"], parent_name, username, temp_password])
                else:
                    parent_id = parent_map[mobile]
            cur.execute("""INSERT INTO students(student_id,name,department,parent_id)
                VALUES(%s,%s,%s,%s) ON CONFLICT(student_id) DO NOTHING""",
                (row["student_id"], row["name"], row["department"], parent_id))

        session_map = {}
        cur.execute("SELECT id FROM teachers ORDER BY id LIMIT 1")
        first_teacher = cur.fetchone()
        legacy_teacher_id = first_teacher["id"] if first_teacher else None
        for row in src.execute("SELECT session_id,subject,session_date,session_time FROM class_sessions"):
            cur.execute("""SELECT id FROM class_sessions WHERE subject=%s AND session_date=%s AND session_time=%s AND teacher_id IS NOT DISTINCT FROM %s LIMIT 1""",
                        (row["subject"], row["session_date"], row["session_time"], legacy_teacher_id))
            existing = cur.fetchone()
            if existing:
                session_map[row["session_id"]] = existing["id"]
            else:
                cur.execute("""INSERT INTO class_sessions(subject,session_date,session_time,teacher_id)
                    VALUES(%s,%s,%s,%s) RETURNING id""", (row["subject"], row["session_date"], row["session_time"], legacy_teacher_id))
                session_map[row["session_id"]] = cur.fetchone()["id"]

        for row in src.execute("SELECT session_id,student_id,status FROM attendance_records"):
            new_session = session_map.get(row["session_id"])
            if new_session:
                cur.execute("""INSERT INTO attendance_records(session_id,student_id,status)
                    VALUES(%s,%s,%s) ON CONFLICT(session_id,student_id) DO NOTHING""",
                    (new_session, row["student_id"], row["status"] or "Present"))

src.close()
if credentials:
    with open("parent_login_credentials.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Student ID", "Parent Name", "Parent Username", "Temporary Password"])
        writer.writerows(credentials)
    print("Parent login credentials saved to parent_login_credentials.csv. Keep it private and share securely.")
print("SQLite data import finished. Existing data was imported where IDs did not already exist.")
