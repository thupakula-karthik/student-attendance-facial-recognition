
const $ = s => document.querySelector(s);

let token = localStorage.getItem('teacher_token') || '';
let teacherName = localStorage.getItem('teacher_name') || '';
let activeId = null;
let stream = null;
let timer = null;
let busy = false;

async function api(path, opts = {}) {
    opts.headers = {
        ...(opts.headers || {}),
        ...(token ? { Authorization: 'Bearer ' + token } : {})
    };

    const r = await fetch(API_BASE + path, opts);
    const ct = r.headers.get('content-type') || '';

    if (!r.ok) {
        const d = ct.includes('json') ? await r.json() : {};
        throw Error(d.error || 'Request failed');
    }

    return ct.includes('json') ? r.json() : r.blob();
}

function formObj(f) {
    return Object.fromEntries(new FormData(f).entries());
}

function msg(el, t, isError = false) {
    el.innerHTML = `<div class="msg ${isError ? 'error' : ''}">${t}</div>`;
}

async function load() {
    $('#login').classList.add('hidden');
    $('#dashboard').classList.remove('hidden');
    $('#logout').classList.remove('hidden');

    $('#teacherName').textContent = teacherName;

    const d = await api('/teacher/sessions');

    $('#sessions').innerHTML = d.sessions.length
        ? d.sessions.map(s => `
            <div class="session">
                <div>
                    <b>${s.subject}</b><br>
                    <small>${s.session_date} · ${s.session_time}</small>
                </div>
                <button data-id="${s.id}" data-name="${s.subject}"
                    style="width:auto">Open scanner</button>
            </div>
        `).join('')
        : '<p class="muted">No class sessions created yet.</p>';

    document.querySelectorAll('[data-id]').forEach(b => {
        b.onclick = () => openSession(
            Number(b.dataset.id),
            b.dataset.name
        );
    });
}

async function openSession(id, name) {
    stopCamera();
    activeId = id;

    $('#scanner').classList.remove('hidden');
    $('#activeSession').textContent =
        `Selected session: ${name} (#${id})`;

    await refreshAttendance();

    $('#scanner').scrollIntoView({ behavior: 'smooth' });
}

async function refreshAttendance() {
    if (!activeId) return;

    const d = await api(
        `/teacher/sessions/${activeId}/attendance`
    );

    $('#attendance').innerHTML =
        '<table><tr><th>Student ID</th><th>Name</th><th>Status</th></tr>' +
        d.attendance.map(a => `
            <tr>
                <td>${a.student_id}</td>
                <td>${a.name}</td>
                <td>${a.status}</td>
            </tr>
        `).join('') +
        '</table>';
}

// Teacher login
$('#loginForm').onsubmit = async e => {
    e.preventDefault();

    try {
        const r = await fetch(API_BASE + '/auth/login', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                ...formObj(e.target),
                role: 'teacher'
            })
        });

        const d = await r.json();

        if (!r.ok) throw Error(d.error || 'Login failed');

        token = d.token;
        teacherName = d.name;

        localStorage.setItem('teacher_token', token);
        localStorage.setItem('teacher_name', teacherName);

        await load();

    } catch (x) {
        msg($('#loginMsg'), x.message, true);
    }
};

// Logout
$('#logout').onclick = () => {
    stopCamera();

    localStorage.removeItem('teacher_token');
    localStorage.removeItem('teacher_name');

    location.reload();
};

// Create class session
$('#sessionForm').onsubmit = async e => {
    e.preventDefault();

    try {
        const d = await api('/teacher/sessions', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(formObj(e.target))
        });

        msg($('#sessionMsg'), d.message);
        e.target.reset();

        await load();

    } catch (x) {
        msg($('#sessionMsg'), x.message, true);
    }
};

// Change password
$('#passwordForm').onsubmit = async e => {
    e.preventDefault();

    try {
        const d = await api('/auth/change-password', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(formObj(e.target))
        });

        msg($('#passwordMsg'), d.message);
        e.target.reset();

    } catch (x) {
        msg($('#passwordMsg'), x.message, true);
    }
};

// Start classroom camera
$('#startCamera').onclick = async () => {
    try {
        if (!activeId) {
            throw Error('Select a class session first.');
        }

        if (stream) return;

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

        scanFrame();
        timer = setInterval(scanFrame, 2200);

    } catch (x) {
        stopCamera();
        msg($('#scanMsg'), x.message, true);
    }
};

// Scan all faces in classroom
async function scanFrame() {
    if (!stream || busy || !activeId) return;

    const v = $('#video');
    const c = $('#canvas');

    if (!v.videoWidth) return;

    busy = true;

    try {
        c.width = v.videoWidth;
        c.height = v.videoHeight;

        c.getContext('2d').drawImage(v, 0, 0);

        const blob = await new Promise(resolve => {
            c.toBlob(resolve, 'image/jpeg', 0.82);
        });

        if (!blob) {
            throw Error('Could not capture camera image.');
        }

        const fd = new FormData();
        fd.append('image', blob, 'classroom.jpg');

        const d = await api(
            `/teacher/sessions/${activeId}/recognize`,
            {
                method: 'POST',
                body: fd
            }
        );

        if (d.status !== 'ok') {
            throw Error(d.message || 'Recognition failed.');
        }

        const messages = [];

        for (const r of (d.results || [])) {
            if (r.status === 'present') {
                messages.push(
                    `PRESENT: ${r.name} (${r.student_id})`
                );
            } else if (r.status === 'already_marked') {
                messages.push(
                    `ALREADY PRESENT: ${r.name} (${r.student_id})`
                );
            } else if (r.status === 'unknown') {
                messages.push('Unknown face - not marked.');
            } else if (r.status === 'uncertain') {
                messages.push('Uncertain face match - not marked.');
            } else if (r.status === 'face_processing_error') {
                messages.push('A face could not be processed.');
            }
        }

        if (d.detected_faces === 0) {
            messages.push('No faces detected in this frame.');
        }

        messages.push(`Detected faces: ${d.detected_faces}`);
        messages.push(`Present: ${d.present_students}/${d.total_students}`);
        messages.push(`Students remaining: ${d.remaining_students}`);

        $('#scanMsg').textContent = messages.join('\n');

        await refreshAttendance();

        if (
            d.total_students > 0 &&
            d.remaining_students === 0
        ) {
            stopCamera();

            $('#scanMsg').textContent =
                'All registered students are marked Present. Camera stopped.';
        }

    } catch (x) {
        $('#scanMsg').textContent = x.message;

    } finally {
        busy = false;
    }
}

// Stop camera
function stopCamera() {
    if (timer) {
        clearInterval(timer);
    }

    timer = null;

    if (stream) {
        stream.getTracks().forEach(t => t.stop());
    }

    stream = null;

    if ($('#video')) {
        $('#video').srcObject = null;
    }
}

$('#stopCamera').onclick = stopCamera;

// Refresh attendance
$('#refreshAttendance').onclick = () => {
    refreshAttendance().catch(x => {
        msg($('#scanMsg'), x.message, true);
    });
};

// Mark remaining students Absent
$('#markAbsent').onclick = async () => {
    if (!activeId) return;

    if (!confirm(
        'Mark every student without a Present record as Absent for this session?'
    )) return;

    try {
        const d = await api(
            `/teacher/sessions/${activeId}/mark-remaining-absent`,
            { method: 'POST' }
        );

        msg($('#scanMsg'), d.message);
        await refreshAttendance();

    } catch (x) {
        msg($('#scanMsg'), x.message, true);
    }
};

// Download Excel attendance report
$('#export').onclick = async () => {
    try {
        if (!activeId) {
            throw Error('Select a class session first.');
        }

        const blob = await api(
            `/teacher/sessions/${activeId}/export`
        );

        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');

        a.href = url;
        a.download = `attendance_session_${activeId}.xlsx`;
        a.click();

        URL.revokeObjectURL(url);

    } catch (x) {
        msg($('#scanMsg'), x.message, true);
    }
};

// Restore teacher login session
if (token) {
    load().catch(x => {
        localStorage.removeItem('teacher_token');
        localStorage.removeItem('teacher_name');

        token = '';

        $('#login').classList.remove('hidden');
        msg($('#loginMsg'), x.message, true);
    });
}
