
const $ = selector => document.querySelector(selector);

let token = localStorage.getItem("mgmt_token") || "";
let stream = null;
let samples = [];
let allStudents = [];

/* ================= COMMON FUNCTIONS ================= */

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

async function api(path, options = {}) {
    const headers = {
        ...(options.headers || {}),
        ...(token ? { Authorization: "Bearer " + token } : {})
    };

    const response = await fetch(API_BASE + path, {
        ...options,
        headers
    });

    const contentType = response.headers.get("content-type") || "";

    const data = contentType.includes("application/json")
        ? await response.json()
        : await response.blob();

    if (!response.ok) {
        throw new Error(data.error || "Request failed.");
    }

    return data;
}

function setHTML(selector, html) {
    const element = $(selector);
    if (element) element.innerHTML = html;
}

/* ================= NAVIGATION ================= */

function openTab(view) {
    document.querySelectorAll("[data-section]").forEach(section => {
        section.classList.toggle(
            "hidden",
            section.dataset.section !== view
        );
    });

    document.querySelectorAll("[data-view]").forEach(button => {
        const selected = button.dataset.view === view;

        button.classList.toggle("secondary", !selected);
    });

    const breadcrumb = $("#breadcrumbs");

    if (breadcrumb) {
        const names = {
            registration: "Student Registration",
            attendance: "Student Attendance",
            teachers: "Teachers",
            parents: "Parents",
            reports: "Reports",
            alerts: "Absence Alerts"
        };

        breadcrumb.textContent =
            "Management / " + (names[view] || view);
    }
}

document.querySelectorAll("[data-view]").forEach(button => {
    button.addEventListener("click", () => {
        openTab(button.dataset.view);
    });
});

/* ================= STUDENT TABLE ================= */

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
                        <th>Branch / Department</th>
                        <th>Parent Name</th>
                        <th>Face Samples</th>
                        <th>Action</th>
                    </tr>
                </thead>

                <tbody>
                    ${students.map(student => `
                        <tr>
                            <td>${escapeHTML(student.student_id)}</td>
                            <td>${escapeHTML(student.name)}</td>
                            <td>${escapeHTML(student.branch || student.department)}</td>
                            <td>${escapeHTML(student.parent_name)}</td>
                            <td>${escapeHTML(student.face_samples)}</td>
                            <td>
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

            const confirmed = confirm(
                "Are you sure you want to delete student " +
                studentId +
                "?\n\nThis action may affect linked attendance records."
            );

            if (!confirmed) return;

            try {
                await api(
                    "/management/students/" +
                    encodeURIComponent(studentId),
                    { method: "DELETE" }
                );

                alert("Student deleted successfully.");

                await load();
            } catch (error) {
                alert("Student deletion failed: " + error.message);
            }
        });
    });
}

/* ================= STUDENT FILTERS ================= */

function populateFilter(selector, values, firstLabel) {
    const element = $(selector);
    if (!element) return;

    const previousValue = element.value;

    element.innerHTML =
        `<option value="">${firstLabel}</option>` +
        [...new Set(values.filter(Boolean))]
            .sort()
            .map(value => `
                <option value="${escapeHTML(value)}">
                    ${escapeHTML(value)}
                </option>
            `).join("");

    if ([...element.options].some(option =>
        option.value === previousValue
    )) {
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
        const studentBranch = student.branch || student.department || "";
        const studentYear = String(student.study_year || "");
        const studentSection = student.section || "";

        const matchesBranch =
            !branch || studentBranch === branch;

        const matchesYear =
            !year || studentYear === year;

        const matchesSection =
            !section || studentSection === section;

        const matchesSearch =
            !search ||
            String(student.student_id || "").toLowerCase().includes(search) ||
            String(student.name || "").toLowerCase().includes(search);

        return matchesBranch &&
            matchesYear &&
            matchesSection &&
            matchesSearch;
    });

    renderStudents(filtered);
}

["branchFilter", "yearFilter", "sectionFilter"].forEach(id => {
    const element = $("#" + id);
    if (element) {
        element.addEventListener("change", filterStudents);
    }
});

const studentSearch = $("#studentSearch");

if (studentSearch) {
    studentSearch.addEventListener("input", filterStudents);
}

/* ================= LOAD DASHBOARD ================= */

async function load() {
    const [overview, studentData, teacherData, parentData] =
        await Promise.all([
            api("/management/overview"),
            api("/management/students"),
            api("/management/teachers"),
            api("/management/parents")
        ]);

    const students = studentData.students || [];
    const teachers = teacherData.teachers || [];
    const parents = parentData.parents || [];

    allStudents = students;

    /* Statistics */

    setHTML("#stats",
        Object.entries(overview).map(([key, value]) => `
            <div class="stat">
                <b>${escapeHTML(value)}</b>
                ${escapeHTML(key.replace(/_/g, " "))}
            </div>
        `).join("")
    );

    /* Student filters */

    populateFilter(
        "#branchFilter",
        students.map(student => student.branch || student.department),
        "All Branches"
    );

    populateFilter(
        "#sectionFilter",
        students.map(student => student.section),
        "All Sections"
    );

    filterStudents();

    /* Teacher list */

    if (!teachers.length) {
        setHTML("#teachers",
            '<p class="muted">No teachers registered.</p>'
        );
    } else {
        setHTML("#teachers", `
            <div style="overflow-x:auto">
                <table>
                    <thead>
                        <tr>
                            <th>Name</th>
                            <th>Department</th>
                            <th>Username</th>
                            <th>Status</th>
                            <th>Actions</th>
                        </tr>
                    </thead>

                    <tbody>
                        ${teachers.map(teacher => `
                            <tr>
                                <td>${escapeHTML(teacher.name)}</td>
                                <td>${escapeHTML(teacher.department)}</td>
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
    }

    /* Teacher enable / disable */

    document.querySelectorAll(".teacherToggle").forEach(button => {
        button.onclick = async () => {
            try {
                const active = button.dataset.active === "true";

                await api(
                    "/management/teachers/" + button.dataset.id,
                    {
                        method: "PUT",
                        headers: {
                            "Content-Type": "application/json"
                        },
                        body: JSON.stringify({ active: !active })
                    }
                );

                await load();
            } catch (error) {
                alert(error.message);
            }
        };
    });

    /* Teacher password reset */

    document.querySelectorAll(".teacherReset").forEach(button => {
        button.onclick = async () => {
            const password = prompt(
                "Enter new temporary password (minimum 8 characters):"
            );

            if (!password) return;

            if (password.length < 8) {
                alert("Password must contain at least 8 characters.");
                return;
            }

            try {
                await api(
                    "/management/teachers/" + button.dataset.id,
                    {
                        method: "PUT",
                        headers: {
                            "Content-Type": "application/json"
                        },
                        body: JSON.stringify({ password })
                    }
                );

                alert("Teacher password updated.");
            } catch (error) {
                alert(error.message);
            }
        };
    });

    /* Parent list */

    if (!parents.length) {
        setHTML("#parents",
            '<p class="muted">No parent accounts registered.</p>'
        );
    } else {
        setHTML("#parents", `
            <div style="overflow-x:auto">
                <table>
                    <thead>
                        <tr>
                            <th>Parent Name</th>
                            <th>User ID</th>
                            <th>Mobile</th>
                            <th>Action</th>
                        </tr>
                    </thead>

                    <tbody>
                        ${parents.map(parent => `
                            <tr>
                                <td>${escapeHTML(parent.name)}</td>
                                <td>${escapeHTML(parent.username)}</td>
                                <td>${escapeHTML(parent.mobile)}</td>
                                <td>
                                    <button
                                        type="button"
                                        class="secondary parentReset"
                                        data-id="${escapeHTML(parent.id)}">
                                        Reset Password
                                    </button>
                                </td>
                            </tr>
                        `).join("")}
                    </tbody>
                </table>
            </div>
        `);
    }

    document.querySelectorAll(".parentReset").forEach(button => {
        button.onclick = async () => {
            const password = prompt(
                "Enter new temporary password (minimum 8 characters):"
            );

            if (!password) return;

            if (password.length < 8) {
                alert("Password must contain at least 8 characters.");
                return;
            }

            try {
                await api(
                    "/management/parents/" + button.dataset.id,
                    {
                        method: "PUT",
                        headers: {
                            "Content-Type": "application/json"
                        },
                        body: JSON.stringify({ password })
                    }
                );

                alert("Parent password updated.");
            } catch (error) {
                alert(error.message);
            }
        };
    });

    /* Features requiring additional backend APIs */

    setHTML(
        "#attendanceSummary",
        '<p class="muted">Actual attendance reports will appear after the attendance API is connected.</p>'
    );

    setHTML(
        "#branchYearRecords",
        '<p class="muted">Branch and year reports require the reporting API.</p>'
    );

    setHTML(
        "#alerts",
        '<p class="muted">Absence alerts require the alert API.</p>'
    );
}

/* ================= LOGIN ================= */

const loginForm = $("#loginForm");

if (loginForm) {
    loginForm.addEventListener("submit", async event => {
        event.preventDefault();

        try {
            const response = await fetch(API_BASE + "/auth/login", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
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

            await load();

            $("#login")?.classList.add("hidden");
            $("#dashboard")?.classList.remove("hidden");
            $("#logout")?.classList.remove("hidden");

            openTab("registration");

        } catch (error) {
            showMessage($("#loginMsg"), error.message, true);
        }
    });
}

/* ================= LOGOUT ================= */

const logoutButton = $("#logout");

if (logoutButton) {
    logoutButton.onclick = () => {
        localStorage.removeItem("mgmt_token");

        if (stream) {
            stream.getTracks().forEach(track => track.stop());
            stream = null;
        }

        token = "";
        location.reload();
    };
}

/* ================= TEACHER REGISTRATION ================= */

const teacherForm = $("#teacherForm");

if (teacherForm) {
    teacherForm.addEventListener("submit", async event => {
        event.preventDefault();

        try {
            const form = formObject(teacherForm);

            const payload = {
                name: form.name,
                department: form.department || form.assigned_branch,
                username: form.username,
                password: form.password
            };

            const data = await api("/management/teachers", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify(payload)
            });

            showMessage(
                $("#teacherMsg"),
                data.message || "Teacher registered."
            );

            teacherForm.reset();

            await load();

        } catch (error) {
            showMessage($("#teacherMsg"), error.message, true);
        }
    });
}

/* ================= CAMERA ================= */

const startCameraButton = $("#startCamera");

if (startCameraButton) {
    startCameraButton.onclick = async () => {
        try {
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

            showMessage($("#studentMsg"), "Camera started.");

        } catch (error) {
            showMessage(
                $("#studentMsg"),
                "Camera permission error: " + error.message,
                true
            );
        }
    };
}

/* ================= CAPTURE FACE ================= */

const captureButton = $("#capture");

if (captureButton) {
    captureButton.onclick = () => {
        const video = $("#video");
        const canvas = $("#canvas");

        if (!video || !canvas || !video.videoWidth) {
            showMessage(
                $("#studentMsg"),
                "Start the camera first.",
                true
            );
            return;
        }

        canvas.width = video.videoWidth;
        canvas.height = video.videoHeight;

        canvas.getContext("2d").drawImage(
            video,
            0,
            0,
            canvas.width,
            canvas.height
        );

        canvas.toBlob(blob => {
            if (!blob) {
                showMessage(
                    $("#studentMsg"),
                    "Could not capture face sample.",
                    true
                );
                return;
            }

            samples.push(blob);

            const count = $("#sampleCount");

            if (count) {
                count.textContent =
                    samples.length + " samples captured";
            }

            showMessage(
                $("#studentMsg"),
                "Face sample captured."
            );

        }, "image/jpeg", 0.88);
    };
}

/* ================= STUDENT + PARENT REGISTRATION ================= */

const studentForm = $("#studentForm");

if (studentForm) {
    studentForm.addEventListener("submit", async event => {
        event.preventDefault();

        try {
            if (!samples.length) {
                throw new Error("Capture at least one face sample.");
            }

            const form = formObject(studentForm);

            const formData = new FormData();

            formData.append("student_id", form.student_id);
            formData.append("name", form.name);

            formData.append(
                "department",
                form.branch || ""
            );

            /* Additional fields for the upgraded backend */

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
                    "sample" + (index + 1) + ".jpg"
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

            await load();

        } catch (error) {
            showMessage($("#studentMsg"), error.message, true);
        }
    });
}

/* ================= CHANGE PASSWORD ================= */

const passwordForm = $("#passwordForm");

if (passwordForm) {
    passwordForm.addEventListener("submit", async event => {
        event.preventDefault();

        try {
            const data = await api("/auth/change-password", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify(formObject(passwordForm))
            });

            showMessage(
                $("#passwordMsg"),
                data.message || "Password changed successfully."
            );

            passwordForm.reset();

        } catch (error) {
            showMessage($("#passwordMsg"), error.message, true);
        }
    });
}

/* ================= INITIAL LOAD ================= */

if (token) {
    load()
        .then(() => {
            $("#login")?.classList.add("hidden");
            $("#dashboard")?.classList.remove("hidden");
            $("#logout")?.classList.remove("hidden");

            openTab("registration");
        })
        .catch(error => {
            console.error("Dashboard loading error:", error);

            localStorage.removeItem("mgmt_token");
            token = "";

            $("#login")?.classList.remove("hidden");
            $("#dashboard")?.classList.add("hidden");
            $("#logout")?.classList.add("hidden");

            showMessage(
                $("#loginMsg"),
                "Please log in again. " + error.message,
                true
            );
        });
}
