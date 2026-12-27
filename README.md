<div align="center">

# 🎓 Student Attendance & Risk Analysis
### FACE RECOGNITION • ATTENDANCE INSIGHTS • ROLE-BASED PORTALS

**A multi-portal attendance management project exploring facial recognition and attendance monitoring for educational environments.**

[![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://python.org/)
[![Flask](https://img.shields.io/badge/Flask-000000?style=for-the-badge&logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![OpenCV](https://img.shields.io/badge/OpenCV-5C3EE8?style=for-the-badge&logo=opencv&logoColor=white)](https://opencv.org/)

</div>

---

## 🎬 The idea

Manual attendance workflows can be time-consuming to manage and review. This project explores a connected attendance platform with separate experiences for administrators, teachers and parents, supported by a shared backend.

## 🧑‍💼 Four connected parts

| Portal / Service | Main responsibility |
|---|---|
| 🏢 **Management** | Manage teacher and parent accounts, student records and face enrollment. |
| 👩‍🏫 **Teacher** | Create class sessions, record attendance and export reports. |
| 👨‍👩‍👧 **Parent** | View attendance information for linked students. |
| ⚙️ **Shared API** | Handle authentication, recognition, database operations and notifications. |

## 🧭 System architecture

```mermaid
flowchart TD
    M["Management Portal"] --> API["Shared Flask API"]
    T["Teacher Portal"] --> API
    P["Parent Portal"] --> API
    API --> DB[("PostgreSQL")]
    API --> FACE["YuNet Detection + SFace Matching"]
    API --> SMS["Twilio Notifications"]
```

## ✨ Main capabilities

- Management of teacher, parent and student accounts.
- Browser-camera face enrollment.
- Teacher-created class attendance sessions.
- Camera-based attendance workflow.
- Session attendance review and Excel export.
- Parent access to linked student attendance.
- Overall, monthly and subject-wise attendance views.
- Optional SMS summaries and configured attendance warnings.

## 🛠️ Technology stack

| Area | Technologies |
|---|---|
| Backend | Python, Flask |
| Database | PostgreSQL |
| Authentication | Werkzeug password hashing, JWT |
| Face detection | YuNet |
| Face recognition | SFace, ONNX |
| Frontend | HTML, CSS, JavaScript |
| Notifications | Twilio SMS |
| Deployment | Vercel |

## 🗂️ Repository structure

```text
attendance-vercel/
├── backend/
│   ├── app.py
│   ├── requirements.txt
│   ├── download_models.py
│   └── migrate_sqlite.py
└── portals/
    ├── management/
    ├── teacher/
    └── parent/
```

## 🚀 Local backend setup

Open Windows CMD in the `backend` directory:

```cmd
py -m venv .venv
.venv\Scripts\activate
py -m pip install -r requirements.txt
py download_models.py
```

Set the required environment variables, then run:

```cmd
py app.py
```

The local API is expected at `http://127.0.0.1:5000`. Configure each portal's `config.js` with the correct API base URL. Production deployments require secure, restricted CORS settings and valid secrets.

## 🔐 Privacy, security and recognition limitations

This project handles student information and facial data. Use consented test data and protect biometric records.

- Restrict management, teacher and parent access by role.
- Do not publish real student photographs, biometric samples, attendance databases or contact details.
- Use HTTPS for browser camera access.
- Define retention and deletion procedures for biometric information.
- Facial recognition can produce false matches or missed detections; lighting, camera quality and face angle affect results.
- Teachers should verify records rather than treating automated recognition as infallible.
- Review applicable institutional privacy requirements before real-world use.

## 👨‍💻 Developer

**Thupakula Karthik** · [GitHub](https://github.com/thupakula-karthik) · [LinkedIn](https://www.linkedin.com/in/karthikkucet/)

---

<div align="center">

**Exploring smarter attendance workflows for education.** 🎓

</div>
