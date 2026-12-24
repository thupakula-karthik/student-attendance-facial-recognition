# Student Attendance and Risk Analysis System — Three Independent Websites

This package separates the user-facing portals into three independent Vercel projects and uses one shared Flask API + PostgreSQL database.

## Project structure

```text
attendance-vercel/
  backend/                 # Shared Flask API (deploy as Vercel project 1)
    app.py                 # Authentication, management, teacher, parent, recognition API
    requirements.txt
    pyproject.toml
    vercel.json
    download_models.py     # Vercel build downloads YuNet + SFace ONNX files
    migrate_sqlite.py      # Optional importer for the old attendance.db
    models/                # Model files downloaded at build time
  portals/
    management/            # Independent Management website (Vercel project 2)
    teacher/               # Independent Teacher website (Vercel project 3)
    parent/                # Independent Parent website (Vercel project 4)
```

The three portals are separate websites and have different deployment URLs. They do not link through a shared dashboard. They call the shared API deployment. The API is a fourth Vercel project and connects to one PostgreSQL database.

## What is implemented

- Management login; create teacher accounts; enable/disable teachers; reset teacher passwords.
- Management creates parent accounts and can reset parent passwords.
- Management registers students and captures face samples from the browser camera.
- YuNet face detection and SFace face matching in the API.
- Teacher login; create class sessions; live browser-camera recognition; attendance list; mark remaining students absent; Excel export.
- Parent login; sees only students linked to their account; overall and monthly/subject-wise attendance; password change.
- Passwords are stored as Werkzeug password hashes, not plain text.
- Monthly SMS includes total classes, present, absent, overall percentage, subject-wise details and a warning when attendance is below 70%.
- Monthly job is idempotent per parent/student/month.

## Important design notes

1. **Deploy four Vercel projects:** one shared API and three independent static portals. This is how the three websites can have separate URLs while sharing one database.
2. **Use PostgreSQL, not SQLite, in the cloud.** Vercel function files are not persistent storage. Create a PostgreSQL database (for example, on Neon) and use its pooled or direct connection string with SSL.
3. The browser captures a still frame from the classroom webcam and sends it to the API for YuNet/SFace matching. Camera access requires HTTPS in deployed websites.
4. The ONNX model binaries are not included in this ZIP. `download_models.py` is configured as the Vercel Python build script and downloads the official OpenCV Zoo models during the backend build. Check the build log to confirm both downloads completed.
5. SMS is not sent until Twilio credentials and a permitted sender number are configured. The scheduled monthly report runs daily at 00:30 India time and sends only on the first day of a month, for the previous month. Vercel Hobby schedules run once per day; the scheduled invocation may occur within its UTC hour.
6. The attendance denominator is the number of class sessions created for the cohort in that month. For accurate absence records in the teacher's session view and Excel file, use **Mark remaining absent** after the class. Monthly totals count each created session whether or not an absent row was manually inserted.
7. The recognition thresholds are starting values (`0.363` score and `0.05` ambiguity margin) carried forward from the earlier project. Test with consented student samples and adjust only after evaluating false matches and missed matches. Face recognition is not perfect; a teacher should verify attendance records.

## Step 1 — Create the shared database

Create a PostgreSQL database and copy its connection string. It should look like:

```text
postgresql://USER:PASSWORD@HOST/DATABASE?sslmode=require
```

The API creates its tables automatically on the first request.

## Step 2 — Deploy the shared backend API

1. Push this complete folder to a private GitHub repository.
2. In Vercel, create a new project from that repository.
3. Set **Root Directory** to `backend`.
4. Set the following Environment Variables in the backend Vercel project:

```text
DATABASE_URL=your PostgreSQL connection string
JWT_SECRET=a long random secret (at least 32 characters)
SECRET_KEY=a different long random secret
MANAGEMENT_USERNAME=manager
MANAGEMENT_PASSWORD=choose-a-strong-management-password
CRON_SECRET=a third long random secret
TWILIO_ACCOUNT_SID=your Twilio SID (optional until SMS is enabled)
TWILIO_AUTH_TOKEN=your Twilio token (optional until SMS is enabled)
TWILIO_PHONE_NUMBER=your approved Twilio sender (optional until SMS is enabled)
ALLOWED_ORIGINS=https://YOUR-MANAGEMENT.vercel.app,https://YOUR-TEACHER.vercel.app,https://YOUR-PARENT.vercel.app
```

5. Deploy. The `pyproject.toml` build script downloads YuNet and SFace. If it fails, run `python download_models.py` locally in `backend`, commit the resulting `backend/models/*.onnx` files to the private repository, and redeploy.
6. Test `https://YOUR-BACKEND.vercel.app/health`. It should return `{"status":"ok",...}`.

## Step 3 — Set the API URL in all three portals

In each folder below, open `config.js` and replace the placeholder with your backend URL:

- `portals/management/config.js`
- `portals/teacher/config.js`
- `portals/parent/config.js`

Example:

```js
window.API_BASE = "https://YOUR-BACKEND.vercel.app";
```

## Step 4 — Deploy the three independent websites

Create three more Vercel projects from the same GitHub repository. Set each project's Root Directory separately:

| Vercel project | Root Directory | Website purpose |
|---|---|---|
| Management | `portals/management` | Student, teacher and parent account management |
| Teacher | `portals/teacher` | Class sessions and live face attendance |
| Parent | `portals/parent` | Student attendance reports |

Each project gets its own URL, for example `attendance-management.vercel.app`, `attendance-teacher.vercel.app`, and `attendance-parent.vercel.app`.

After the three URLs are created, update the backend's `ALLOWED_ORIGINS` environment variable with the exact three URLs, then redeploy the backend.

## Step 5 — First login and registration

- Management URL: sign in with `MANAGEMENT_USERNAME` and `MANAGEMENT_PASSWORD` environment values.
- Create a Parent account in Management first.
- Create a Teacher account in Management.
- Register each Student and choose the matching Parent account. Capture at least one clear face sample; 3–5 different clear samples are recommended.
- Give the teacher and parent their usernames and temporary passwords securely. They can change their passwords after login.
- Teacher logs into the Teacher URL, creates a session, opens the scanner and starts the camera.
- Parent logs into the Parent URL to see only the student(s) linked to that parent account.

## Step 6 — Monthly SMS

Add the three Twilio environment variables to the backend project. Set `CRON_SECRET` too. The `backend/vercel.json` schedule calls `/api/cron/monthly-notifications` daily at 19:00 UTC (00:30 India time). The API checks the India date and sends the previous month's summary only on the first day of the month. The endpoint requires:

```text
Authorization: Bearer YOUR_CRON_SECRET
```

Do not share your Twilio token or database connection string. For production use, verify the sender, recipient consent and applicable messaging rules.

## Optional — Import the old SQLite data

The old `attendance.db` is deliberately **not copied into this ZIP**, because it may contain student and parent personal data. Keep your original database private. To import it:

1. Copy your existing `attendance.db` into the `backend` folder on your PC.
2. Install backend dependencies and set `DATABASE_URL` in the same CMD session.
3. Run `python migrate_sqlite.py` from the backend folder.
4. The script imports teachers, students, sessions and attendance. It creates new parent accounts and writes their temporary login details to `parent_login_credentials.csv`. Keep that CSV private and share each parent login securely.

The importer does not migrate old face images. Register face samples again through the Management website so that embeddings are generated by the YuNet/SFace model versions deployed with this project.

## Local Windows CMD testing

The deployed websites need a PostgreSQL database URL and the ONNX model files. For local API testing, open CMD in `backend` and run:

```cmd
py -m pip install -r requirements.txt
py download_models.py
set DATABASE_URL=your_postgresql_connection_string
set JWT_SECRET=replace_with_a_long_random_secret
set MANAGEMENT_PASSWORD=choose_a_strong_password
set MANAGEMENT_USERNAME=manager
set ALLOWED_ORIGINS=*
py app.py
```

The API starts at `http://127.0.0.1:5000`. For the static portals, open a second CMD window and run `py -m http.server 5500` from one portal folder at a time; then open `http://127.0.0.1:5500`. Set that portal's `config.js` to `http://127.0.0.1:5000` for local testing. Do not leave `ALLOWED_ORIGINS=*` in production.

## Security / deployment checklist

- Use a private source repository because the application handles face data and student records.
- Keep `.env`, database credentials, Twilio credentials and generated parent credential CSV files out of Git.
- Use strong, unique secrets and passwords.
- Use HTTPS only for production camera access.
- Restrict `ALLOWED_ORIGINS` to the three deployed portal URLs.
- Keep database backups and restrict database access.
- Obtain appropriate consent and follow applicable school policies and privacy requirements before processing student face data.
- This package is a deployable starting implementation, not a claim of completed production security certification. Test login, camera, recognition accuracy, reports, database backups and SMS delivery before using real attendance.
