
const $ = selector => document.querySelector(selector);

let token = localStorage.getItem("parent_token") || "";
let parentName = localStorage.getItem("parent_name") || "";

function escapeHTML(value) {
    return String(value ?? "").replace(/[&<>"']/g, char => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;"
    })[char]);
}

function showMessage(element, message, type = "") {
    element.textContent = message;
    element.className = type;
}

async function readResponse(response) {
    const contentType = response.headers.get("content-type") || "";

    if (contentType.includes("application/json")) {
        return await response.json();
    }

    const text = await response.text();
    throw new Error(text || "Unexpected server response.");
}

async function api(path, options = {}) {
    const headers = {
        ...(options.headers || {})
    };

    if (token) {
        headers.Authorization = "Bearer " + token;
    }

    if (options.body && !headers["Content-Type"]) {
        headers["Content-Type"] = "application/json";
    }

    const response = await fetch(API_BASE + path, {
        ...options,
        headers
    });

    const data = await readResponse(response);

    if (!response.ok) {
        throw new Error(data.message || data.error || "Request failed.");
    }

    return data;
}

function percentage(present, total) {
    if (!total) return 0;
    return Math.round((present / total) * 10000) / 100;
}

function attendanceClass(value) {
    if (value < 75) return "low";
    return "good";
}

function currentMonth() {
    const now = new Date();
    return [
        now.getFullYear(),
        String(now.getMonth() + 1).padStart(2, "0")
    ].join("-");
}

function studentCard(student) {
    const total = Number(student.total || 0);
    const present = Number(student.present || 0);
    const absent = Number(student.absent || 0);
    const percent = Number(
        student.percentage ?? percentage(present, total)
    );

    const studentId = escapeHTML(student.student_id);

    return `
        <section class="panel student-card">
            <h2>${escapeHTML(student.name)}</h2>

            <div class="details">
                <p>
                    <strong>Roll Number:</strong>
                    ${studentId}
                </p>

                <p>
                    <strong>Branch:</strong>
                    ${escapeHTML(student.branch || "-")}
                </p>

                <p>
                    <strong>Year:</strong>
                    ${escapeHTML(student.study_year || "-")}
                </p>

                <p>
                    <strong>Department:</strong>
                    ${escapeHTML(student.department || "-")}
                </p>
            </div>

            <div class="stats">
                <div class="stat">
                    <span>Total Classes</span>
                    <strong>${total}</strong>
                </div>

                <div class="stat">
                    <span>Attended</span>
                    <strong>${present}</strong>
                </div>

                <div class="stat">
                    <span>Missed</span>
                    <strong>${absent}</strong>
                </div>
            </div>

            <div class="percentage-section">
                <div class="percentage-heading">
                    <strong>Overall Attendance</strong>
                    <strong class="${attendanceClass(percent)}">
                        ${percent.toFixed(2)}%
                    </strong>
                </div>

                <div class="progress">
                    <div
                        class="progress-fill ${attendanceClass(percent)}"
                        style="width:${Math.max(0, Math.min(100, percent))}%"
                    ></div>
                </div>

                ${
                    percent < 75
                    ? `<p class="alert">
                        Attendance is below 75%. Please monitor attendance.
                       </p>`
                    : `<p class="success">
                        Attendance is at or above 75%.
                       </p>`
                }
            </div>

            <div class="monthly-section">
                <h3>Monthly Attendance Report</h3>

                <div class="field">
                    <label for="month-${studentId}">Select Month</label>
                    <input
                        type="month"
                        id="month-${studentId}"
                        value="${currentMonth()}"
                    >
                </div>

                <button
                    type="button"
                    class="monthly-btn"
                    data-student="${studentId}"
                >
                    View Monthly Report
                </button>

                <div
                    id="monthly-${studentId}"
                    class="monthly-result"
                    aria-live="polite"
                ></div>
            </div>
        </section>
    `;
}

async function load() {
    const data = await api("/parent/summary");

    parentName = data.parent_name || parentName;
    localStorage.setItem("parent_name", parentName);

    $("#parentName").textContent = parentName;

    $("#login").classList.add("hidden");
    $("#dashboard").classList.remove("hidden");
    $("#logout").classList.remove("hidden");

    const students = data.students || [];

    if (!students.length) {
        $("#students").innerHTML = `
            <section class="panel">
                <p>No students are linked to this parent account.</p>
            </section>
        `;
        return;
    }

    $("#students").innerHTML = students.map(studentCard).join("");

    document.querySelectorAll(".monthly-btn").forEach(button => {
        button.addEventListener("click", () => {
            const studentId = button.dataset.student;
            monthly(studentId);
        });
    });
}

async function monthly(studentId) {
    const monthInput = $("#month-" + studentId);
    const resultElement = $("#monthly-" + studentId);

    const month = monthInput.value;

    if (!month) {
        showMessage(resultElement, "Please select a month.", "error");
        return;
    }

    resultElement.innerHTML = "<p>Loading monthly report...</p>";

    try {
        const data = await api(
            `/parent/students/${encodeURIComponent(studentId)}/monthly?month=${encodeURIComponent(month)}`
        );

        const subjects = data.subjects || [];

        let subjectHTML = "";

        if (subjects.length) {
            subjectHTML = `
                <h4>Subject-wise Attendance</h4>

                <div class="table-wrap">
                    <table>
                        <thead>
                            <tr>
                                <th>Subject</th>
                                <th>Total</th>
                                <th>Present</th>
                                <th>Absent</th>
                                <th>Percentage</th>
                            </tr>
                        </thead>

                        <tbody>
                            ${subjects.map(subject => {
                                const subjectPercent = Number(
                                    subject.percentage ??
                                    percentage(
                                        Number(subject.present || 0),
                                        Number(subject.total || 0)
                                    )
                                );

                                return `
                                    <tr>
                                        <td>${escapeHTML(subject.subject)}</td>
                                        <td>${Number(subject.total || 0)}</td>
                                        <td>${Number(subject.present || 0)}</td>
                                        <td>${Number(subject.absent || 0)}</td>
                                        <td>${subjectPercent.toFixed(2)}%</td>
                                    </tr>
                                `;
                            }).join("")}
                        </tbody>
                    </table>
                </div>
            `;
        } else {
            subjectHTML = "<p>No subject-wise records available for this month.</p>";
        }

        const total = Number(data.total || 0);
        const present = Number(data.present || 0);
        const absent = Number(data.absent || 0);

        const percent = Number(
            data.percentage ?? percentage(present, total)
        );

        resultElement.innerHTML = `
            <div class="report-summary">
                <h4>Report for ${escapeHTML(data.month || month)}</h4>

                <div class="stats">
                    <div class="stat">
                        <span>Total</span>
                        <strong>${total}</strong>
                    </div>

                    <div class="stat">
                        <span>Present</span>
                        <strong>${present}</strong>
                    </div>

                    <div class="stat">
                        <span>Absent</span>
                        <strong>${absent}</strong>
                    </div>
                </div>

                <p>
                    <strong>Monthly Attendance:</strong>
                    ${percent.toFixed(2)}%
                </p>

                ${subjectHTML}
            </div>
        `;

    } catch (error) {
        resultElement.innerHTML = `
            <p class="error">${escapeHTML(error.message)}</p>
        `;
    }
}

$("#loginForm").addEventListener("submit", async event => {
    event.preventDefault();

    const message = $("#loginMsg");
    showMessage(message, "Logging in...");

    const username = $("#username").value.trim();
    const password = $("#loginPassword").value;

    try {
        const response = await fetch(API_BASE + "/auth/login", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                role: "parent",
                username,
                password
            })
        });

        const data = await readResponse(response);

        if (!response.ok) {
            throw new Error(data.message || data.error || "Login failed.");
        }

        if (!data.token) {
            throw new Error("Login response did not contain a token.");
        }

        token = data.token;
        parentName = data.name || username;

        localStorage.setItem("parent_token", token);
        localStorage.setItem("parent_name", parentName);

        await load();

        showMessage(message, "");

    } catch (error) {
        token = "";
        localStorage.removeItem("parent_token");
        localStorage.removeItem("parent_name");

        showMessage(message, error.message, "error");
    }
});

$("#logout").addEventListener("click", () => {
    token = "";
    parentName = "";

    localStorage.removeItem("parent_token");
    localStorage.removeItem("parent_name");

    $("#dashboard").classList.add("hidden");
    $("#login").classList.remove("hidden");
    $("#logout").classList.add("hidden");

    $("#loginForm").reset();
    $("#students").innerHTML = "";
    showMessage($("#loginMsg"), "");
});

$("#passwordForm").addEventListener("submit", async event => {
    event.preventDefault();

    const message = $("#passwordMsg");

    const oldPassword = $("#oldPassword").value;
    const newPassword = $("#newPassword").value;

    if (newPassword.length < 8) {
        showMessage(
            message,
            "New password must contain at least 8 characters.",
            "error"
        );
        return;
    }

    showMessage(message, "Updating password...");

    try {
        const data = await api("/auth/change-password", {
            method: "POST",
            body: JSON.stringify({
                old_password: oldPassword,
                new_password: newPassword
            })
        });

        showMessage(
            message,
            data.message || "Password changed successfully.",
            "success"
        );

        $("#passwordForm").reset();

    } catch (error) {
        showMessage(message, error.message, "error");
    }
});

if (token) {
    load().catch(error => {
        console.error("Parent portal loading error:", error);

        token = "";
        localStorage.removeItem("parent_token");
        localStorage.removeItem("parent_name");

        $("#login").classList.remove("hidden");
        $("#dashboard").classList.add("hidden");
        $("#logout").classList.add("hidden");

        showMessage(
            $("#loginMsg"),
            "Session expired. Please login again.",
            "error"
        );
    });
}
