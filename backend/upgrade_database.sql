
BEGIN;

-- 1. STUDENT PROFILE UPGRADES
ALTER TABLE students
    ADD COLUMN IF NOT EXISTS branch TEXT,
    ADD COLUMN IF NOT EXISTS study_year TEXT,
    ADD COLUMN IF NOT EXISTS section TEXT,
    ADD COLUMN IF NOT EXISTS student_mobile TEXT;

-- Preserve the existing department value as the initial branch.
UPDATE students
SET branch = department
WHERE branch IS NULL OR branch = '';

-- 2. TEACHER PROFILE UPGRADES
ALTER TABLE teachers
    ADD COLUMN IF NOT EXISTS mobile TEXT,
    ADD COLUMN IF NOT EXISTS assigned_branch TEXT;

UPDATE teachers
SET assigned_branch = department
WHERE assigned_branch IS NULL OR assigned_branch = '';

-- 3. BRANCH MASTER TABLE
CREATE TABLE IF NOT EXISTS branches (
    id SERIAL PRIMARY KEY,
    branch_name TEXT UNIQUE NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

INSERT INTO branches (branch_name)
SELECT DISTINCT branch
FROM students
WHERE branch IS NOT NULL AND branch <> ''
ON CONFLICT (branch_name) DO NOTHING;

INSERT INTO branches (branch_name)
SELECT DISTINCT assigned_branch
FROM teachers
WHERE assigned_branch IS NOT NULL AND assigned_branch <> ''
ON CONFLICT (branch_name) DO NOTHING;

-- 4. TEACHER ASSIGNED BRANCHES
CREATE TABLE IF NOT EXISTS teacher_branches (
    id BIGSERIAL PRIMARY KEY,
    teacher_id INTEGER NOT NULL
        REFERENCES teachers(id) ON DELETE CASCADE,
    branch_name TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE (teacher_id, branch_name)
);

INSERT INTO teacher_branches (teacher_id, branch_name)
SELECT id, assigned_branch
FROM teachers
WHERE assigned_branch IS NOT NULL AND assigned_branch <> ''
ON CONFLICT (teacher_id, branch_name) DO NOTHING;

-- 5. CLASS SESSION BRANCH
ALTER TABLE class_sessions
    ADD COLUMN IF NOT EXISTS branch TEXT;

UPDATE class_sessions cs
SET branch = t.assigned_branch
FROM teachers t
WHERE cs.teacher_id = t.id
  AND (cs.branch IS NULL OR cs.branch = '');

-- 6. PARENT LEAVE NOTES
CREATE TABLE IF NOT EXISTS leave_notes (
    id BIGSERIAL PRIMARY KEY,
    student_id TEXT NOT NULL
        REFERENCES students(student_id) ON DELETE CASCADE,
    parent_id INTEGER NOT NULL
        REFERENCES parents(id) ON DELETE CASCADE,
    session_id INTEGER NOT NULL
        REFERENCES class_sessions(id) ON DELETE CASCADE,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Pending'
        CHECK (status IN ('Pending', 'Approved', 'Rejected')),
    submitted_at TIMESTAMPTZ DEFAULT NOW(),
    reviewed_at TIMESTAMPTZ,
    review_comment TEXT,
    UNIQUE (student_id, session_id)
);

-- 7. CONSECUTIVE ABSENCE ALERT HISTORY
CREATE TABLE IF NOT EXISTS absence_alerts (
    id BIGSERIAL PRIMARY KEY,
    student_id TEXT NOT NULL
        REFERENCES students(student_id) ON DELETE CASCADE,
    parent_id INTEGER
        REFERENCES parents(id) ON DELETE SET NULL,
    alert_type TEXT NOT NULL DEFAULT 'THREE_CONSECUTIVE_ABSENCES',
    event_key TEXT UNIQUE NOT NULL,
    consecutive_absences INTEGER NOT NULL DEFAULT 3,
    first_absent_date DATE,
    last_absent_date DATE,
    message TEXT NOT NULL,
    management_seen BOOLEAN NOT NULL DEFAULT FALSE,
    notification_channel TEXT,
    notification_status TEXT NOT NULL DEFAULT 'Pending',
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 8. PERFORMANCE INDEXES
CREATE INDEX IF NOT EXISTS idx_students_branch_year_section
ON students(branch, study_year, section);

CREATE INDEX IF NOT EXISTS idx_teachers_assigned_branch
ON teachers(assigned_branch);

CREATE INDEX IF NOT EXISTS idx_teacher_branches_teacher
ON teacher_branches(teacher_id);

CREATE INDEX IF NOT EXISTS idx_sessions_branch_date
ON class_sessions(branch, session_date);

CREATE INDEX IF NOT EXISTS idx_attendance_session_student
ON attendance_records(session_id, student_id);

CREATE INDEX IF NOT EXISTS idx_attendance_student_status
ON attendance_records(student_id, status);

CREATE INDEX IF NOT EXISTS idx_leave_notes_parent
ON leave_notes(parent_id, submitted_at DESC);

CREATE INDEX IF NOT EXISTS idx_leave_notes_session
ON leave_notes(session_id, status);

CREATE INDEX IF NOT EXISTS idx_absence_alerts_management
ON absence_alerts(management_seen, created_at DESC);

COMMIT;
