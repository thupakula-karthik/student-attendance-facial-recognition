
const $ = selector => document.querySelector(selector);

let token = localStorage.getItem("mgmt_token") || "";
let stream = null;
let samples = [];
let allStudents = [];
let dashboardLoaded = false;
let loadingDashboard = false;
let currentView = "registration";
let selectedStudentId = null;

const API = API_BASE;

/* =====================================================
   COMMON FUNCTIONS
===================================================== */

function escapeHTML(value) {
    return String(value ?? "").replace(/[&<>"']/g, char => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;"
    })[char]);
}

function showMessage(element, message, error = false) {
    if (!element) return;

    element.innerHTML = `
        <div class="msg ${error ? "error" : ""}">
            ${escapeHTML(message)}
        </div>
    `;
}

function formObject(form) {
    return Object.fromEntries(new FormData(form).entries());
}

function setHTML(selector, html) {
    const element = $(selector);
    if (element) element.innerHTML = html;
}

function formatDate(value) {
    if (!value) return "-";

    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;

    return date.toLocaleDateString("en-IN");
}

async function api(path, options = {}) {
    const headers = {
        ...(options.headers || {}),
        ...(token ? { Authorization: "Bearer " + token } : {})
    };

    const response = await fetch(API + path, {
        ...options,
        headers
    });

    const contentType = response.headers.get("content-type") || "";

    let data;

    if (contentType.includes("application/json")) {
        data = await response.json();
    } else if (
        contentType.includes("spreadsheet") ||
        contentType.includes("application/pdf") ||
        contentType.includes("octet-stream")
    ) {
        data = await response.blob();
    } else {
        data = await response.text();
    }

    if (!response.ok) {
        const message =
            typeof data === "object"
                ? data.error || data.message
                : data;

        throw new Error(message || `Request failed (${response.status}).`);
    }

    return data;
}

async function downloadFile(path, fallbackName) {
    const blob = await api(path);

    if (!(blob instanceof Blob)) {
        throw new Error("The server did not return a downloadable file.");
    }

    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");

    link.href = url;
    link.download = fallbackName;
    document.body.appendChild(link);
    link.click();
    link.remove();

    URL.revokeObjectURL(url);
}

function queryString(values) {
    const params = new URLSearchParams();

    Object.entries(values).forEach(([key, value]) => {
        if (value !== undefined && value !== null && value !== "") {
            params.set(key, value);
        }
    });

    return params.toString();
}

function requireLogin() {
    if (!token) {
        $("#login")?.classList.remove("hidden");
        $("#dashboard")?.classList.add("hidden");
        $("#logout")?.classList.add("hidden");
        return false;
    }

    return true;
}

/* =====================================================
   NAVIGATION
===================================================== */

function openTab(view) {
    const validViews = [
        "registration",
        "attendance",
        "teachers",
        "parents",
        "reports",
        "alerts"
    ];

    if (!validViews.includes(view)) return;

    currentView = view;

    document.querySelectorAll("[data-section]").forEach(section => {
        section.classList.toggle(
            "hidden",
            section.dataset.section !== view
        );
    });

    document.querySelectorAll("[data-view]").forEach(button => {
        const selected = button.dataset.view === view;

        button.classList.toggle("secondary", !selected);
        button.setAttribute("aria-current", selected ? "page" : "false");
    });

    const names = {
        registration: "Student Registration",
        attendance: "Student Attendance",
        teachers: "Teachers",
        parents: "Parents",
        reports: "Reports",
        alerts: "Absence Alerts"
    };

    const breadcrumb = $("#breadcrumbs");

    if (breadcrumb) {
        breadcrumb.textContent = "Management / " + names[view];
    }

    // Load only the data required by the selected tab.
    if (view === "reports") {
        loadReports().catch(error => {
            showMessage($("#attendanceSummary"), error.message, true);
        });
    }

    if (view === "alerts") {
        loadAbsenceAlerts().catch(error => {
            showMessage($("#alerts"), error.message, true);
        });
    }

    if (view === "attendance") {
        filterStudents();
    }
}

document.querySelectorAll("[data-view]").forEach(button => {
    button.addEventListener("click", () => {
        openTab(button.dataset.view);
    });
});

/* =====================================================
   STUDENT TABLE
===================================================== */

function renderStudents(students) {
    if (!students.length) {
        setHTML("#students", '<p class="muted">No students found.</p>');
        return;
    }

    setHTML("#students", `
        <div style="overflow-x:auto">
            <table>
                <thead>
                    <tr>
                        <th>Roll Number</th>
                        <th>Student Name</th>
                        <th>Branch</th>
                        <th>Year</th>
                        <th>Section</th>
                        <th>Parent Name</th>
                        <th>Face Samples</th>
                        <th>Actions</th>
                    </tr>
                </thead>
                <tbody>
                    ${students.map(student => `
                        <tr>
                            <td>${escapeHTML(student.student_id)}</td>
                            <td>${escapeHTML(student.name)}</td>
                            <td>${escapeHTML(student.branch || student.department)}</td>
                            <td>${escapeHTML(student.study_year)}</td>
                            <td>${escapeHTML(student.section)}</td>
                            <td>${escapeHTML(student.parent_name)}</td>
                            <td>${escapeHTML(student.face_samples)}</td>
                            <td>
                                <button
                                    type="button"
                                    class="secondary studentProfile"
                                    data-id="${escapeHTML(student.student_id)}">
                                    View
                                </button>

                                <button
                                    type="button"
                                    class="danger studentDelete"
                                    data-id="${escapeHTML(student.student_id)}">
                                    Delete
                                </button>
                            </td>
                        </tr>
                    `).join("")}
                </tbody>
            </table>
        </div>
    `);

    document.querySelectorAll(".studentDelete").forEach(button => {
        button.addEventListener("click", async () => {
            const studentId = button.dataset.id;

            if (!confirm(
                `Delete student ${studentId}?\n\n` +
                "This also deletes the student's face templates and attendance history."
            )) return;

            try {
                await api(
                    "/management/students/" + encodeURIComponent(studentId),
                    { method: "DELETE" }
                );

                alert("Student deleted successfully.");

                await loadDashboardData();
            } catch (error) {
                alert("Student deletion failed: " + error.message);
            }
        });
    });

    document.querySelectorAll(".studentProfile").forEach(button => {
        button.addEventListener("click", () => {
            openStudentProfile(button.dataset.id);
        });
    });
}

/* =====================================================
   STUDENT FILTERS
===================================================== */

function populateFilter(selector, values, firstLabel) {
    const element = $(selector);
    if (!element) return;

    const previousValue = element.value;

    const uniqueValues = [...new Set(
        values
            .filter(value => value !== null && value !== undefined)
            .map(value => String(value).trim())
            .filter(Boolean)
    )].sort();

    element.innerHTML =
        `<option value="">${escapeHTML(firstLabel)}</option>` +
        uniqueValues.map(value => `
            <option value="${escapeHTML(value)}">
                ${escapeHTML(value)}
            </option>
        `).join("");

    if (uniqueValues.includes(previousValue)) {
        element.value = previousValue;
    }
}

function filterStudents() {
    const branch = $("#branchFilter")?.value || "";
    const year = $("#yearFilter")?.value || "";
    const section = $("#sectionFilter")?.value || "";

    const search = ($("#studentSearch")?.value || "")
        .trim()
        .toLowerCase();

    const filtered = allStudents.filter(student => {
        const studentBranch =
            student.branch || student.department || "";

        const studentYear = String(student.study_year || "");
        const studentSection = String(student.section || "");

        const matchesBranch = !branch || studentBranch === branch;
        const matchesYear = !year || studentYear === year;
        const matchesSection = !section || studentSection === section;

        const matchesSearch =
            !search ||
            String(student.student_id || "").toLowerCase().includes(search) ||
            String(student.name || "").toLowerCase().includes(search);

        return (
            matchesBranch &&
            matchesYear &&
            matchesSection &&
            matchesSearch
        );
    });

    renderStudents(filtered);
}

["branchFilter", "yearFilter", "sectionFilter"].forEach(id => {
    $("#" + id)?.addEventListener("change", filterStudents);
});

$("#studentSearch")?.addEventListener("input", filterStudents);

/* =====================================================
   DASHBOARD DATA
===================================================== */

async function loadDashboardData(force = false) {
    if (loadingDashboard) return;

    if (dashboardLoaded && !force) return;

    loadingDashboard = true;

    try {
        const [overview, studentData, teacherData, parentData] =
            await Promise.all([
                api("/management/overview"),
                api("/management/students"),
                api("/management/teachers"),
                api("/management/parents")
            ]);

        allStudents = studentData.students || [];

        renderOverview(overview);
        renderStudentsAndFilters();
        renderTeachers(teacherData.teachers || []);
        renderParents(parentData.parents || []);

        dashboardLoaded = true;

    } finally {
        loadingDashboard = false;
    }
}

function renderOverview(overview) {
    setHTML(
        "#stats",
        Object.entries(overview).map(([key, value]) => `
            <div class="stat">
                <b>${escapeHTML(value)}</b>
                ${escapeHTML(key.replace(/_/g, " "))}
            </div>
        `).join("")
    );
}

function renderStudentsAndFilters() {
    populateFilter(
        "#branchFilter",
        allStudents.map(student => student.branch || student.department),
        "All Branches"
    );

    populateFilter(
        "#sectionFilter",
        allStudents.map(student => student.section),
        "All Sections"
    );

    filterStudents();
}

/* =====================================================
   TEACHER DIRECTORY
===================================================== */

function renderTeachers(teachers) {
    if (!teachers.length) {
        setHTML("#teachers", '<p class="muted">No teachers registered.</p>');
        return;
    }

    setHTML("#teachers", `
        <div style="overflow-x:auto">
            <table>
                <thead>
                    <tr>
                        <th>Name</th>
                        <th>Subject</th>
                        <th>Assigned Branch</th>
                        <th>Mobile</th>
                        <th>Username</th>
                        <th>Status</th>
                        <th>Actions</th>
                    </tr>
                </thead>
                <tbody>
                    ${teachers.map(teacher => `
                        <tr>
                            <td>${escapeHTML(teacher.name)}</td>
                            <td>${escapeHTML(teacher.subject)}</td>
                            <td>${escapeHTML(teacher.assigned_branch || teacher.department)}</td>
                            <td>${escapeHTML(teacher.mobile)}</td>
                            <td>${escapeHTML(teacher.username)}</td>
                            <td>${teacher.active ? "Active" : "Disabled"}</td>
                            <td>
                                <button
                                    type="button"
                                    class="secondary teacherToggle"
                                    data-id="${escapeHTML(teacher.id)}"
                                    data-active="${teacher.active}">
                                    ${teacher.active ? "Disable" : "Enable"}
                                </button>

                                <button
                                    type="button"
                                    class="secondary teacherReset"
                                    data-id="${escapeHTML(teacher.id)}">
                                    Reset Password
                                </button>
                            </td>
                        </tr>
                    `).join("")}
                </tbody>
            </table>
        </div>
    `);

    document.querySelectorAll(".teacherToggle").forEach(button => {
        button.addEventListener("click", async () => {
            try {
                const active = button.dataset.active === "true";

                await api("/management/teachers/" + button.dataset.id, {
                    method: "PUT",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ active: !active })
                });

                await loadDashboardData(true);
            } catch (error) {
                alert(error.message);
            }
        });
    });

    document.querySelectorAll(".teacherReset").forEach(button => {
        button.addEventListener("click", async () => {
            const password = prompt(
                "Enter new temporary password (minimum 8 characters):"
            );

            if (!password) return;

            if (password.length < 8) {
                alert("Password must contain at least 8 characters.");
                return;
            }

            try {
                await api("/management/teachers/" + button.dataset.id, {
                    method: "PUT",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ password })
                });

                alert("Teacher password updated.");
            } catch (error) {
                alert(error.message);
            }
        });
    });
}

/* =====================================================
   PARENT DIRECTORY
===================================================== */

function renderParents(parents) {
    if (!parents.length) {
        setHTML("#parents", '<p class="muted">No parent accounts registered.</p>');
        return;
    }

    setHTML("#parents", `
        <div style="overflow-x:auto">
            <table>
                <thead>
                    <tr>
                        <th>Parent Name</th>
                        <th>User ID</th>
                        <th>Mobile</th>
                        <th>Linked Students</th>
                        <th>Actions</th>
                    </tr>
                </thead>
                <tbody>
                    ${parents.map(parent => `
                        <tr>
                            <td>${escapeHTML(parent.name)}</td>
                            <td>${escapeHTML(parent.username)}</td>
                            <td>${escapeHTML(parent.mobile)}</td>
                            <td>${escapeHTML(parent.linked_students ?? 0)}</td>
                            <td>
                                <button
                                    type="button"
                                    class="secondary parentReset"
                                    data-id="${escapeHTML(parent.id)}">
                                    Reset Password
                                </button>

                                <button
                                    type="button"
                                    class="danger parentDelete"
                                    data-id="${escapeHTML(parent.id)}"
                                    data-name="${escapeHTML(parent.name)}"
                                    data-linked="${escapeHTML(parent.linked_students ?? 0)}">
                                    Delete
                                </button>
                            </td>
                        </tr>
                    `).join("")}
                </tbody>
            </table>
        </div>
    `);

    document.querySelectorAll(".parentReset").forEach(button => {
        button.addEventListener("click", async () => {
            const password = prompt(
                "Enter new temporary password (minimum 8 characters):"
            );

            if (!password) return;

            if (password.length < 8) {
                alert("Password must contain at least 8 characters.");
                return;
            }

            try {
                await api("/management/parents/" + button.dataset.id, {
                    method: "PUT",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ password })
                });

                alert("Parent password updated.");
            } catch (error) {
                alert(error.message);
            }
        });
    });

    document.querySelectorAll(".parentDelete").forEach(button => {
        button.addEventListener("click", async () => {
            const linked = Number(button.dataset.linked || 0);

            const message = linked
                ? `Delete parent account ${button.dataset.name}?\n\n` +
                  `${linked} linked student(s) will remain registered, ` +
                  "but will no longer be linked to this parent account. " +
                  "Attendance history will be preserved."
                : `Delete parent account ${button.dataset.name}?`;

            if (!confirm(message)) return;

            try {
                await api("/management/parents/" + button.dataset.id, {
                    method: "DELETE"
                });

                alert("Parent account deleted. Student records and attendance history were preserved.");

                await loadDashboardData(true);
            } catch (error) {
                alert("Parent deletion failed: " + error.message);
            }
        });
    });
}

/* =====================================================
   REPORTS
===================================================== */

function prepareReportControls() {
    const container = $("#attendanceSummary");
    if (!container || $("#reportStartDate")) return;

    container.innerHTML = `
        <div class="grid">
            <div class="field">
                <label>From Date</label>
                <input type="date" id="reportStartDate">
            </div>

            <div class="field">
                <label>To Date</label>
                <input type="date" id="reportEndDate">
            </div>

            <div class="field">
                <label>Branch</label>
                <select id="reportBranch">
                    <option value="">All Branches</option>
                </select>
            </div>

            <div class="field">
                <label>Year</label>
                <select id="reportYear">
                    <option value="">All Years</option>
                    <option value="1">1st Year</option>
                    <option value="2">2nd Year</option>
                    <option value="3">3rd Year</option>
                    <option value="4">4th Year</option>
                </select>
            </div>
        </div>

        <div class="row">
            <button type="button" id="loadAttendanceReport">
                View Attendance Report
            </button>

            <button type="button" id="downloadAttendanceReport">
                Export Attendance Excel
            </button>
        </div>

        <div id="attendanceReportResults"></div>
    `;

    populateFilter(
        "#reportBranch",
        allStudents.map(student => student.branch || student.department),
        "All Branches"
    );

    $("#loadAttendanceReport")?.addEventListener("click", () => {
        loadAttendanceReport().catch(error => {
            showMessage($("#attendanceReportResults"), error.message, true);
        });
    });

    $("#downloadAttendanceReport")?.addEventListener("click", async () => {
        try {
            await downloadFile(
                "/management/reports/attendance/export?" +
                getReportQuery(),
                "attendance_report.xlsx"
            );
        } catch (error) {
            alert("Excel export failed: " + error.message);
        }
    });
}

function getReportQuery() {
    return queryString({
        start_date: $("#reportStartDate")?.value,
        end_date: $("#reportEndDate")?.value,
        branch: $("#reportBranch")?.value,
        study_year: $("#reportYear")?.value
    });
}

async function loadAttendanceReport() {
    const results = $("#attendanceReportResults");

    if (results) {
        results.innerHTML = '<p class="muted">Loading attendance report...</p>';
    }

    const data = await api(
        "/management/reports/attendance?" + getReportQuery()
    );

    const rows = data.records || [];

    if (!rows.length) {
        setHTML(
            "#attendanceReportResults",
            '<p class="muted">No attendance records found for these filters.</p>'
        );
        return;
    }

    setHTML("#attendanceReportResults", `
        <p>
            <b>Total Sessions:</b> ${escapeHTML(data.total_sessions ?? 0)}
            &nbsp; | &nbsp;
            <b>Students:</b> ${escapeHTML(data.total_students ?? 0)}
        </p>

        <div style="overflow-x:auto">
            <table>
                <thead>
                    <tr>
                        <th>Student ID</th>
                        <th>Name</th>
                        <th>Branch</th>
                        <th>Year</th>
                        <th>Total Classes</th>
                        <th>Present</th>
                        <th>Absent</th>
                        <th>Attendance %</th>
                    </tr>
                </thead>
                <tbody>
                    ${rows.map(row => `
                        <tr>
                            <td>${escapeHTML(row.student_id)}</td>
                            <td>${escapeHTML(row.name)}</td>
                            <td>${escapeHTML(row.branch)}</td>
                            <td>${escapeHTML(row.study_year)}</td>
                            <td>${escapeHTML(row.total)}</td>
                            <td>${escapeHTML(row.present)}</td>
                            <td>${escapeHTML(row.absent)}</td>
                            <td>${escapeHTML(row.percentage)}%</td>
                        </tr>
                    `).join("")}
                </tbody>
            </table>
        </div>
    `);
}

async function loadBranchYearReport() {
    const container = $("#branchYearRecords");
    if (!container) return;

    container.innerHTML = '<p class="muted">Loading branch/year report...</p>';

    const data = await api("/management/reports/branch-year");
    const rows = data.records || [];

    if (!rows.length) {
        container.innerHTML = '<p class="muted">No branch/year records available.</p>';
        return;
    }

    container.innerHTML = `
        <div style="overflow-x:auto">
            <table>
                <thead>
                    <tr>
                        <th>Branch</th>
                        <th>Year</th>
                        <th>Students</th>
                        <th>Total Sessions</th>
                        <th>Present Records</th>
                        <th>Absent Records</th>
                        <th>Attendance %</th>
                    </tr>
                </thead>
                <tbody>
                    ${rows.map(row => `
                        <tr>
                            <td>${escapeHTML(row.branch)}</td>
                            <td>${escapeHTML(row.study_year)}</td>
                            <td>${escapeHTML(row.students)}</td>
                            <td>${escapeHTML(row.total_sessions)}</td>
                            <td>${escapeHTML(row.present)}</td>
                            <td>${escapeHTML(row.absent)}</td>
                            <td>${escapeHTML(row.percentage)}%</td>
                        </tr>
                    `).join("")}
                </tbody>
            </table>
        </div>
    `;
}

async function loadReports() {
    prepareReportControls();

    await Promise.all([
        loadAttendanceReport(),
        loadBranchYearReport()
    ]);
}

/* =====================================================
   ABSENCE ALERTS
===================================================== */

async function loadAbsenceAlerts() {
    const container = $("#alerts");
    if (!container) return;

    container.innerHTML = '<p class="muted">Checking consecutive absences...</p>';

    const data = await api("/management/absence-alerts");
    const rows = data.alerts || [];

    if (!rows.length) {
        container.innerHTML = `
            <p class="muted">
                No students currently meet the three-consecutive-class-day absence condition.
            </p>
        `;
        return;
    }

    container.innerHTML = `
        <div style="overflow-x:auto">
            <table>
                <thead>
                    <tr>
                        <th>Student ID</th>
                        <th>Name</th>
                        <th>Branch</th>
                        <th>Year</th>
                        <th>Parent</th>
                        <th>Parent Mobile</th>
                        <th>Consecutive Missed Dates</th>
                    </tr>
                </thead>
                <tbody>
                    ${rows.map(row => `
                        <tr>
                            <td>${escapeHTML(row.student_id)}</td>
                            <td>${escapeHTML(row.name)}</td>
                            <td>${escapeHTML(row.branch)}</td>
                            <td>${escapeHTML(row.study_year)}</td>
                            <td>${escapeHTML(row.parent_name)}</td>
                            <td>${escapeHTML(row.parent_mobile)}</td>
                            <td>${escapeHTML((row.missed_dates || []).join(", "))}</td>
                        </tr>
                    `).join("")}
                </tbody>
            </table>
        </div>
    `;
}

/* =====================================================
   STUDENT PROFILE
===================================================== */

async function openStudentProfile(studentId) {
    selectedStudentId = studentId;

    const profile = $("#studentProfile");
    const details = $("#studentProfileDetails");
    const history = $("#studentAttendanceHistory");

    if (!profile || !details || !history) return;

    profile.classList.remove("hidden");
    details.innerHTML = '<p class="muted">Loading student profile...</p>';
    history.innerHTML = "";

    try {
        const data = await api(
            "/management/students/" +
            encodeURIComponent(studentId) +
            "/attendance"
        );

        const student = data.student || {};
        const records = data.records || [];

        details.innerHTML = `
            <p><b>Student ID:</b> ${escapeHTML(student.student_id)}</p>
            <p><b>Name:</b> ${escapeHTML(student.name)}</p>
            <p><b>Branch:</b> ${escapeHTML(student.branch)}</p>
            <p><b>Year:</b> ${escapeHTML(student.study_year)}</p>
            <p><b>Total Classes:</b> ${escapeHTML(data.total ?? 0)}</p>
            <p><b>Present:</b> ${escapeHTML(data.present ?? 0)}</p>
            <p><b>Absent:</b> ${escapeHTML(data.absent ?? 0)}</p>
            <p><b>Attendance:</b> ${escapeHTML(data.percentage ?? 0)}%</p>
        `;

        if (!records.length) {
            history.innerHTML = '<p class="muted">No attendance history available.</p>';
        } else {
            history.innerHTML = `
                <div style="overflow-x:auto">
                    <table>
                        <thead>
                            <tr>
                                <th>Date</th>
                                <th>Subject</th>
                                <th>Status</th>
                            </tr>
                        </thead>
                        <tbody>
                            ${records.map(record => `
                                <tr>
                                    <td>${escapeHTML(formatDate(record.session_date))}</td>
                                    <td>${escapeHTML(record.subject)}</td>
                                    <td>${escapeHTML(record.status)}</td>
                                </tr>
                            `).join("")}
                        </tbody>
                    </table>
                </div>
            `;
        }
    } catch (error) {
        details.innerHTML = "";
        history.innerHTML = "";
        showMessage(details, error.message, true);
    }
}

$("#backToStudents")?.addEventListener("click", () => {
    $("#studentProfile")?.classList.add("hidden");
    selectedStudentId = null;
});

$("#exportStudentExcel")?.addEventListener("click", async () => {
    if (!selectedStudentId) return;

    try {
        await downloadFile(
            "/management/students/" +
            encodeURIComponent(selectedStudentId) +
            "/attendance/export",
            selectedStudentId + "_attendance.xlsx"
        );
    } catch (error) {
        alert("Student Excel export failed: " + error.message);
    }
});

$("#exportStudentPDF")?.addEventListener("click", () => {
    alert("PDF export is not implemented in the current backend. Excel export is available after the reporting routes are added.");
});

/* =====================================================
   BRANCH REPORT EXPORTS
===================================================== */

$("#exportBranchExcel")?.addEventListener("click", async () => {
    try {
        await downloadFile(
            "/management/reports/branch-year/export",
            "branch_year_report.xlsx"
        );
    } catch (error) {
        alert("Branch/year Excel export failed: " + error.message);
    }
});

$("#exportBranchPDF")?.addEventListener("click", () => {
    alert("PDF export is not implemented in the current backend. Excel export is supported.");
});

/* =====================================================
   LOGIN
===================================================== */

const loginForm = $("#loginForm");

loginForm?.addEventListener("submit", async event => {
    event.preventDefault();

    const submitButton = loginForm.querySelector('[type="submit"]');

    if (submitButton) submitButton.disabled = true;

    try {
        const response = await fetch(API + "/auth/login", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                ...formObject(loginForm),
                role: "management"
            })
        });

        const data = await response.json();

        if (!response.ok || !data.token) {
            throw new Error(data.error || "Login failed.");
        }

        token = data.token;
        localStorage.setItem("mgmt_token", token);

        dashboardLoaded = false;

        await loadDashboardData(true);

        $("#login")?.classList.add("hidden");
        $("#dashboard")?.classList.remove("hidden");
        $("#logout")?.classList.remove("hidden");

        openTab("registration");

    } catch (error) {
        showMessage($("#loginMsg"), error.message, true);
    } finally {
        if (submitButton) submitButton.disabled = false;
    }
});

/* =====================================================
   LOGOUT
===================================================== */

$("#logout")?.addEventListener("click", () => {
    localStorage.removeItem("mgmt_token");

    if (stream) {
        stream.getTracks().forEach(track => track.stop());
        stream = null;
    }

    token = "";
    dashboardLoaded = false;
    location.reload();
});

/* =====================================================
   TEACHER REGISTRATION
===================================================== */

const teacherForm = $("#teacherForm");

teacherForm?.addEventListener("submit", async event => {
    event.preventDefault();

    const submitButton = teacherForm.querySelector('[type="submit"]');

    if (submitButton) submitButton.disabled = true;

    try {
        const form = formObject(teacherForm);

        const payload = {
            name: form.name,
            subject: form.subject,
            assigned_branch: form.assigned_branch,
            department: form.department || form.assigned_branch,
            mobile: form.mobile,
            username: form.username,
            password: form.password
        };

        const data = await api("/management/teachers", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });

        showMessage(
            $("#teacherMsg"),
            data.message || "Teacher registered successfully."
        );

        teacherForm.reset();
        await loadDashboardData(true);

    } catch (error) {
        showMessage($("#teacherMsg"), error.message, true);
    } finally {
        if (submitButton) submitButton.disabled = false;
    }
});

/* =====================================================
   STUDENT CAMERA
===================================================== */

$("#startCamera")?.addEventListener("click", async () => {
    try {
        if (!navigator.mediaDevices?.getUserMedia) {
            throw new Error("Camera access is unavailable in this browser.");
        }

        if (stream) {
            stream.getTracks().forEach(track => track.stop());
        }

        stream = await navigator.mediaDevices.getUserMedia({
            video: { facingMode: "user" },
            audio: false
        });

        const video = $("#video");

        if (video) {
            video.srcObject = stream;
            await video.play();
        }

        showMessage($("#studentMsg"), "Camera started successfully.");

    } catch (error) {
        showMessage(
            $("#studentMsg"),
            "Camera error: " + error.message,
            true
        );
    }
});

/* =====================================================
   CAPTURE FACE SAMPLE
===================================================== */

$("#capture")?.addEventListener("click", () => {
    const video = $("#video");
    const canvas = $("#canvas");

    if (!video || !canvas || !video.videoWidth) {
        showMessage($("#studentMsg"), "Start the camera first.", true);
        return;
    }

    if (samples.length >= 5) {
        showMessage($("#studentMsg"), "Maximum 5 samples allowed.", true);
        return;
    }

    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;

    const context = canvas.getContext("2d");

    context.drawImage(
        video,
        0,
        0,
        canvas.width,
        canvas.height
    );

    canvas.toBlob(blob => {
        if (!blob) {
            showMessage($("#studentMsg"), "Could not capture image.", true);
            return;
        }

        samples.push(blob);

        const count = $("#sampleCount");

        if (count) {
            count.textContent = samples.length + " samples captured";
        }

        showMessage($("#studentMsg"), "Face sample captured.");

    }, "image/jpeg", 0.88);
});

/* =====================================================
   STUDENT + PARENT REGISTRATION
===================================================== */

const studentForm = $("#studentForm");

studentForm?.addEventListener("submit", async event => {
    event.preventDefault();

    const submitButton = studentForm.querySelector('[type="submit"]');

    if (submitButton) submitButton.disabled = true;

    try {
        if (samples.length < 1) {
            throw new Error("Capture at least one face sample.");
        }

        const form = formObject(studentForm);
        const formData = new FormData();

        formData.append("student_id", form.student_id);
        formData.append("name", form.name);
        formData.append("department", form.branch || "");
        formData.append("branch", form.branch || "");
        formData.append("study_year", form.study_year || "");
        formData.append("section", form.section || "");
        formData.append("student_mobile", form.student_mobile || "");

        formData.append("parent_name", form.parent_name || "");
        formData.append("parent_mobile", form.parent_mobile || "");
        formData.append("parent_username", form.parent_username || "");
        formData.append("parent_password", form.parent_password || "");

        samples.forEach((blob, index) => {
            formData.append(
                "face_images",
                blob,
                `sample${index + 1}.jpg`
            );
        });

        const data = await api("/management/students", {
            method: "POST",
            body: formData
        });

        showMessage(
            $("#studentMsg"),
            data.message || "Student registration completed."
        );

        studentForm.reset();
        samples = [];

        if (stream) {
            stream.getTracks().forEach(track => track.stop());
            stream = null;
        }

        if ($("#video")) {
            $("#video").srcObject = null;
        }

        if ($("#sampleCount")) {
            $("#sampleCount").textContent = "0 samples captured";
        }

        await loadDashboardData(true);

    } catch (error) {
        showMessage($("#studentMsg"), error.message, true);
    } finally {
        if (submitButton) submitButton.disabled = false;
    }
});

/* =====================================================
   CHANGE MANAGEMENT PASSWORD
===================================================== */

$("#passwordForm")?.addEventListener("submit", async event => {
    event.preventDefault();

    const form = event.currentTarget;
    const submitButton = form.querySelector('[type="submit"]');

    if (submitButton) submitButton.disabled = true;

    try {
        const data = await api("/auth/change-password", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(formObject(form))
        });

        showMessage(
            $("#passwordMsg"),
            data.message || "Password changed successfully."
        );

        form.reset();

    } catch (error) {
        showMessage($("#passwordMsg"), error.message, true);
    } finally {
        if (submitButton) submitButton.disabled = false;
    }
});

/* =====================================================
   INITIAL LOAD
===================================================== */

async function initializeDashboard() {
    if (!requireLogin()) return;

    try {
        await loadDashboardData(true);

        $("#login")?.classList.add("hidden");
        $("#dashboard")?.classList.remove("hidden");
        $("#logout")?.classList.remove("hidden");

        // Open the default tab only once during initial login.
        openTab("registration");

    } catch (error) {
        console.error("Dashboard loading error:", error);

        localStorage.removeItem("mgmt_token");
        token = "";
        dashboardLoaded = false;

        $("#login")?.classList.remove("hidden");
        $("#dashboard")?.classList.add("hidden");
        $("#logout")?.classList.add("hidden");

        showMessage(
            $("#loginMsg"),
            "Please log in again. " + error.message,
            true
        );
    }
}

initializeDashboard();
