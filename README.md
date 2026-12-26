# Student Attendance and Risk Analysis System

A student attendance management platform built around facial recognition, with separate websites for management, teachers and parents. The portals communicate with a shared Flask API and PostgreSQL database.

## Architecture

The project is organised as four independent deployments:

1. **Management Portal** — student, teacher and parent account administration.
2. **Teacher Portal** — class sessions, camera-based attendance and reports.
3. **Parent Portal** — linked student attendance information.
4. **Shared Backend API** — authentication, face recognition, database operations and notifications.

All three portals communicate with the shared backend API.

## Features

### Management Portal
- Management login.
- Create and manage teacher accounts.
- Enable or disable teacher accounts.
- Reset teacher passwords.
- Create parent accounts and reset parent passwords.
- Register students and associate them with parent accounts.
- Capture student face samples using a browser camera.

### Teacher Portal
- Teacher login.
- Create class attendance sessions.
- Start camera-based facial recognition.
- View attendance records for a session.
- Mark remaining students absent.
- Export attendance data to Excel.

### Parent Portal
- Parent login.
- View only the students linked to the parent account.
- View overall attendance.
- View monthly and subject-wise attendance.
- Change account password.

### Face Recognition and Notifications
- YuNet face detection.
- SFace face matching.
- Browser camera capture.
- Monthly attendance summaries through Twilio SMS when configured.
- Attendance warning when the reported percentage is below the configured threshold.

## Technology Stack

| Layer | Technology |
|---|---|
| Backend API | Python, Flask |
| Database | PostgreSQL |
| Authentication | Werkzeug password hashing, JWT |
| Face detection | YuNet |
| Face recognition | SFace |
| Model format | ONNX |
| Frontend | HTML, CSS, JavaScript |
| Deployment | Vercel |
| SMS notifications | Twilio |

## Project Structure

```text
attendance-vercel/
├── backend/
│   ├── app.py
│   ├── requirements.txt
│   ├── pyproject.toml
│   ├── vercel.json
│   ├── download_models.py
│   └── migrate_sqlite.py
└── portals/
    ├── management/
    ├── teacher/
    └── parent/
```

## Deployment Architecture

Deploy four separate Vercel projects from the same repository.

| Deployment | Root Directory | Purpose |
|---|---|---|
| Backend API | `backend` | Shared API |
| Management | `portals/management` | Administration |
| Teacher | `portals/teacher` | Attendance management |
| Parent | `portals/parent` | Parent attendance view |

The portals need the backend API URL in their respective `config.js` files.

Example:

```js
window.API_BASE = "https://YOUR-BACKEND.vercel.app";
```

Replace the placeholder with the actual deployed backend URL.

## Database

Use PostgreSQL for cloud deployment. The application is designed to use a shared PostgreSQL database for the three portals.

Configure the backend environment variables in the Vercel project:

```text
DATABASE_URL=
JWT_SECRET=
SECRET_KEY=
MANAGEMENT_USERNAME=
MANAGEMENT_PASSWORD=
CRON_SECRET=
ALLOWED_ORIGINS=
```

Optional Twilio configuration:

```text
TWILIO_ACCOUNT_SID=
TWILIO_AUTH_TOKEN=
TWILIO_PHONE_NUMBER=
```

Use strong, unique values for all secrets. Never commit actual credentials or `.env` files.

## Local Backend Setup

Open Windows CMD in the `backend` directory.

```cmd
py -m venv .venv
.venv\Scripts\activate
py -m pip install -r requirements.txt
py download_models.py
```

Set the required environment variables in the CMD session before starting the backend. For example:

```cmd
set DATABASE_URL=YOUR_POSTGRESQL_CONNECTION_STRING
set JWT_SECRET=YOUR_LONG_RANDOM_SECRET
set SECRET_KEY=YOUR_DIFFERENT_RANDOM_SECRET
set MANAGEMENT_USERNAME=manager
set MANAGEMENT_PASSWORD=YOUR_STRONG_PASSWORD
set ALLOWED_ORIGINS=*
py app.py
```

The local API is expected to run at:

```text
http://127.0.0.1:5000
```

For local portal testing, serve each portal directory using a local HTTP server and configure its `config.js` with the local API URL. Do not use `ALLOWED_ORIGINS=*` in production.

## Face Recognition Considerations

Facial recognition is probabilistic. Lighting, camera quality, face angle and image quality can affect results.

- Test recognition using consented sample data.
- Evaluate false matches and missed detections.
- Have teachers verify attendance records.
- Calibrate recognition thresholds using controlled testing rather than assuming a threshold is universally accurate.

## Privacy and Security

This system processes student information and facial data, which require careful protection.

- Obtain appropriate consent before collecting or processing face data.
- Restrict access to management, teacher and parent roles.
- Use HTTPS for deployed camera access.
- Keep database credentials, JWT secrets and SMS credentials private.
- Do not upload real student photographs, biometric samples, attendance databases or parent contact details to a public repository.
- Use a private repository and restrict database access.
- Define a retention and deletion policy for student and biometric data.
- Test authentication, permissions, recognition accuracy, backups and notification delivery before real-world use.

## Author

**Thupakula Karthik**

- GitHub: https://github.com/thupakula-karthik
- LinkedIn: https://www.linkedin.com/in/karthikkucet/
- Portfolio: https://thupakulakarthik.netlify.app/
