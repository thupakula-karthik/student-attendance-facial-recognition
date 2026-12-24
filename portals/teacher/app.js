
const $ = s => document.querySelector(s);

let token = localStorage.getItem('teacher_token') || '';
let teacherName = localStorage.getItem('teacher_name') || '';
let activeId = null;
let stream = null;
let timer = null;
let busy = false;

function escapeHTML(value) {
    return String(value ?? '').replace(/[&<>"']/g, char => ({
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#39;'
    })[char]);
}

function formObj(form) {
    return Object.fromEntries(new FormData(form).entries());
}

function msg(element, text, isError = false) {
    if (!element) return;
    element.textContent = text;
    element.className = isError ? 'msg error' : 'msg';
}

async function api(path, options = {}) {
    const headers = {
        ...(options.headers || {}),
        ...(token ? { Authorization: 'Bearer ' + token } : {})
    };

    const response = await fetch(API_BASE + path, {
        ...options,
        headers
    });

    const contentType = response.headers.get('content-type') || '';
    const data = contentType.includes('application/json')
        ? await response.json()
        : null;

    if (!response.ok) {
        throw Error(data?.error || data?.message || 'Request failed.');
    }

    return data !== null ? data : response.blob();
}

// Convert database year values into the teacher dropdown values.
function normalizeYear(value) {
    const year = String(value ?? '').trim().toLowerCase();

    const yearMap = {
        '1': '1',
        '1st': '1',
        '1st year': '1',
        'first year': '1',
        '2': '2',
        '2nd': '2',
        '2nd year': '2',
        'second year': '2',
        '3': '3',
        '3rd': '3',
        '3rd year': '3',
        'third year': '3',
        '4': '4',
        '4th': '4',
        '4th year': '4',
        'fourth year': '4'
    };

    return yearMap[year] || '';
}

// Load registered branches into the selector.
async function loadBranches() {
    const select = $('#branch');

    select.innerHTML =
        '<option value="">Loading branches...</option>';

    try {
        const data = await api('/teacher/branches');
        const branches = data.branches || [];

        // Backend may return strings or RealDictCursor objects.
        const branchNames = [
            ...new Set(
                branches
                    .map(item => {
                        if (typeof item === 'string') return item;
                        return item?.branch;
                    })
                    .map(branch => String(branch || '').trim())
                    .filter(Boolean)
            )
        ];

        if (!branchNames.length) {
            select.innerHTML =
                '<option value="">No registered branches found</option>';
            return;
        }

        select.innerHTML =
            '<option value="">Select branch</option>' +
            branchNames.map(branch => `
                <option value="${escapeHTML(branch)}">
                    ${escapeHTML(branch)}
                </option>
            `).join('');

    } catch (error) {
        select.innerHTML =
            '<option value="">Failed to load branches</option>';

        console.error('Branch loading error:', error);
        throw error;
    }
}

// Load dashboard and sessions.
async function load() {
    $('#login').classList.add('hidden');
    $('#dashboard').classList.remove('hidden');
    $('#logout').classList.remove('hidden');
    $('#teacherName').textContent = teacherName;

    await loadBranches();

    const data = await api('/teacher/sessions');
    renderSessions(data.sessions || []);
}

function renderSessions(sessions) {
    if (!sessions.length) {
        $('#sessions').innerHTML =
            '<p class="muted">No class sessions created yet.</p>';
        return;
    }

    $('#sessions').innerHTML = sessions.map(session => `
        <div class="session">
            <div>
                <b>${escapeHTML(session.subject)}</b><br>
                <small>
                    Branch: ${escapeHTML(session.branch || '-')}
                    · Year: ${escapeHTML(session.study_year || '-')}
                    <br>
                    ${escapeHTML(session.session_date)}
                    · ${escapeHTML(session.session_time)}
                </small>
            </div>

            <button type="button"
                data-session-id="${Number(session.id)}"
                style="width:auto">
                Open scanner
            </button>
        </div>
    `).join('');

    document.querySelectorAll('[data-session-id]').forEach(button => {
        button.addEventListener('click', () => {
            const session = sessions.find(
                item => Number(item.id) === Number(button.dataset.sessionId)
            );

            if (session) {
                openSession(session).catch(error => {
                    msg($('#scanMsg'), error.message, true);
                });
            }
        });
    });
}

// Open selected session.
async function openSession(session) {
    stopCamera();
    activeId = Number(session.id);

    $('#scanner').classList.remove('hidden');

    $('#activeSession').textContent =
        `Subject: ${session.subject} | Branch: ${session.branch || '-'} | Year: ${session.study_year || '-'} | Session: #${session.id}`;

    $('#scanMsg').textContent = 'Loading class attendance...';

    await refreshAttendance();

    $('#scanner').scrollIntoView({ behavior: 'smooth' });
}

// Load only students belonging to the selected session.
async function refreshAttendance() {
    if (!activeId) return;

    const data = await api(
        `/teacher/sessions/${activeId}/attendance`
    );

    const records = data.attendance || [];

    const present = records.filter(
        item => item.status === 'Present'
    ).length;

    const absent = records.filter(
        item => item.status === 'Absent'
    ).length;

    $('#attendance').innerHTML = `
        <p>
            <b>Present:</b> ${present}
            &nbsp; | &nbsp;
            <b>Absent:</b> ${absent}
            &nbsp; | &nbsp;
            <b>Total:</b> ${records.length}
            &nbsp; | &nbsp;
            <b>Remaining:</b> ${Math.max(0, records.length - present - absent)}
        </p>

        ${records.length ? `
            <div class="table-wrap">
                <table>
                    <thead>
                        <tr>
                            <th>Student ID</th>
                            <th>Name</th>
                            <th>Status</th>
                            <th>Marked At</th>
                        </tr>
                    </thead>

                    <tbody>
                        ${records.map(item => `
                            <tr>
                                <td>${escapeHTML(item.student_id)}</td>
                                <td>${escapeHTML(item.name)}</td>
                                <td>${escapeHTML(item.status)}</td>
                                <td>${escapeHTML(item.marked_at || '-')}</td>
                            </tr>
                        `).join('')}
                    </tbody>
                </table>
            </div>
        ` : `
            <p class="muted">
                No students are registered in this branch and year.
            </p>
        `}
    `;
}

// Login.
$('#loginForm').addEventListener('submit', async event => {
    event.preventDefault();

    try {
        const response = await fetch(API_BASE + '/auth/login', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({
                ...formObj(event.target),
                role: 'teacher'
            })
        });

        const data = await response.json();

        if (!response.ok) {
            throw Error(data.error || 'Login failed.');
        }

        token = data.token;
        teacherName = data.name;

        localStorage.setItem('teacher_token', token);
        localStorage.setItem('teacher_name', teacherName);

        msg($('#loginMsg'), '');

        await load();

    } catch (error) {
        msg($('#loginMsg'), error.message, true);
    }
});

// Logout.
$('#logout').addEventListener('click', () => {
    stopCamera();

    localStorage.removeItem('teacher_token');
    localStorage.removeItem('teacher_name');

    token = '';
    teacherName = '';
    activeId = null;

    location.reload();
});

// Create session with Branch and Year.
$('#sessionForm').addEventListener('submit', async event => {
    event.preventDefault();

    try {
        const details = formObj(event.target);

        if (!details.branch || !details.study_year) {
            throw Error('Select both branch and year.');
        }

        // Normalize year before sending it to the backend.
        details.study_year = normalizeYear(details.study_year);

        if (!details.study_year) {
            throw Error('Please select a valid study year.');
        }

        const data = await api('/teacher/sessions', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify(details)
        });

        msg(
            $('#sessionMsg'),
            data.message || 'Class session created.'
        );

        event.target.reset();

        await load();

    } catch (error) {
        msg($('#sessionMsg'), error.message, true);
    }
});

// Change password.
$('#passwordForm').addEventListener('submit', async event => {
    event.preventDefault();

    try {
        const data = await api('/auth/change-password', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify(formObj(event.target))
        });

        msg(
            $('#passwordMsg'),
            data.message || 'Password changed.'
        );

        event.target.reset();

    } catch (error) {
        msg($('#passwordMsg'), error.message, true);
    }
});

// Start camera.
$('#startCamera').addEventListener('click', async () => {
    try {
        if (!activeId) {
            throw Error('Select a class session first.');
        }

        if (stream) return;

        if (!navigator.mediaDevices?.getUserMedia) {
            throw Error('Camera access is not available in this browser.');
        }

        stream = await navigator.mediaDevices.getUserMedia({
            video: {
                facingMode: 'user',
                width: { ideal: 1280 },
                height: { ideal: 720 }
            },
            audio: false
        });

        $('#video').srcObject = stream;

        await $('#video').play();

        $('#scanMsg').textContent =
            'Camera started. Scanning every 2.2 seconds.';

        await scanFrame();

        if (stream) {
            timer = setInterval(scanFrame, 2200);
        }

    } catch (error) {
        stopCamera();
        msg($('#scanMsg'), error.message, true);
    }
});

// Scan detected faces.
async function scanFrame() {
    if (!stream || busy || !activeId) return;

    const video = $('#video');
    const canvas = $('#canvas');

    if (!video.videoWidth || !video.videoHeight) return;

    busy = true;

    try {
        canvas.width = video.videoWidth;
        canvas.height = video.videoHeight;

        canvas.getContext('2d').drawImage(video, 0, 0);

        const blob = await new Promise(resolve => {
            canvas.toBlob(resolve, 'image/jpeg', 0.82);
        });

        if (!blob) {
            throw Error('Could not capture camera image.');
        }

        const formData = new FormData();
        formData.append('image', blob, 'classroom.jpg');

        const data = await api(
            `/teacher/sessions/${activeId}/recognize`,
            {
                method: 'POST',
                body: formData
            }
        );

        if (data.status !== 'ok') {
            throw Error(data.message || 'Recognition failed.');
        }

        const messages = [];

        for (const result of (data.results || [])) {
            if (result.status === 'present') {
                messages.push(
                    `PRESENT: ${result.name} (${result.student_id})`
                );
            } else if (result.status === 'already_marked') {
                messages.push(
                    `ALREADY PRESENT: ${result.name} (${result.student_id})`
                );
            } else if (result.status === 'already_absent') {
                messages.push(
                    `ALREADY ABSENT: ${result.name} (${result.student_id})`
                );
            } else if (result.status === 'unknown') {
                messages.push('Unknown face - not marked.');
            } else if (result.status === 'uncertain') {
                messages.push('Uncertain face match - not marked.');
            } else if (result.status === 'face_processing_error') {
                messages.push('A face could not be processed.');
            }
        }

        if (data.detected_faces === 0) {
            messages.push('No faces detected in this frame.');
        }

        messages.push(
            `Detected faces: ${data.detected_faces ?? 0}`
        );

        messages.push(
            `Present: ${data.present_students ?? 0}/${data.total_students ?? 0}`
        );

        messages.push(
            `Students remaining: ${data.remaining_students ?? 0}`
        );

        $('#scanMsg').textContent = messages.join('\n');

        await refreshAttendance();

        if (
            data.total_students > 0 &&
            data.remaining_students === 0
        ) {
            stopCamera();

            $('#scanMsg').textContent =
                'All students in this branch and year are marked Present. Camera stopped.';
        }

    } catch (error) {
        $('#scanMsg').textContent = error.message;

    } finally {
        busy = false;
    }
}

// Stop camera.
function stopCamera() {
    if (timer) {
        clearInterval(timer);
        timer = null;
    }

    if (stream) {
        stream.getTracks().forEach(track => track.stop());
        stream = null;
    }

    if ($('#video')) {
        $('#video').pause();
        $('#video').srcObject = null;
    }
}

$('#stopCamera').addEventListener('click', stopCamera);

// Refresh attendance.
$('#refreshAttendance').addEventListener('click', async () => {
    try {
        await refreshAttendance();
    } catch (error) {
        msg($('#scanMsg'), error.message, true);
    }
});

// Mark remaining students Absent.
$('#markAbsent').addEventListener('click', async () => {
    if (!activeId) {
        msg($('#scanMsg'), 'Select a class session first.', true);
        return;
    }

    if (!confirm(
        'Mark every student without a Present record as Absent for this session?'
    )) {
        return;
    }

    try {
        stopCamera();

        const data = await api(
            `/teacher/sessions/${activeId}/mark-remaining-absent`,
            {
                method: 'POST'
            }
        );

        msg(
            $('#scanMsg'),
            `${data.message || 'Remaining students marked Absent.'} (${data.inserted ?? 0} students)`
        );

        await refreshAttendance();

    } catch (error) {
        msg($('#scanMsg'), error.message, true);
    }
});

// Download Excel report.
$('#export').addEventListener('click', async () => {
    try {
        if (!activeId) {
            throw Error('Select a class session first.');
        }

        const blob = await api(
            `/teacher/sessions/${activeId}/export`
        );

        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');

        link.href = url;
        link.download = `attendance_session_${activeId}.xlsx`;

        document.body.appendChild(link);
        link.click();
        link.remove();

        setTimeout(() => URL.revokeObjectURL(url), 1000);

    } catch (error) {
        msg($('#scanMsg'), error.message, true);
    }
});

// Restore login.
if (token) {
    load().catch(error => {
        stopCamera();

        localStorage.removeItem('teacher_token');
        localStorage.removeItem('teacher_name');

        token = '';
        teacherName = '';

        $('#login').classList.remove('hidden');
        $('#dashboard').classList.add('hidden');
        $('#logout').classList.add('hidden');

        msg($('#loginMsg'), error.message, true);
    });
}
