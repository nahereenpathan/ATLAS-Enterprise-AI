
// ==========================================
// ATLAS ENTERPRISE AI - FRONTEND JAVASCRIPT
// AWS FREE: Local Upload + Gemini + Pinecone
// ==========================================

// DOM helper
const $ = id => document.getElementById(id);

// Single-workspace conversation identifier
let conversationId =
    sessionStorage.getItem('atlas_conversation_id') ||
    crypto.randomUUID();

sessionStorage.setItem('atlas_conversation_id', conversationId);

// ==========================================
// NEW CHAT
// ==========================================

$('newChat').onclick = () => {
    conversationId = crypto.randomUUID();

    sessionStorage.setItem(
        'atlas_conversation_id',
        conversationId
    );

    $('messages').replaceChildren();
    toast('Started a new conversation');
};

// ==========================================
// TOAST
// ==========================================

const toast = msg => {
    const el = $('toast');

    el.textContent = msg;
    el.style.display = 'block';

    setTimeout(() => {
        el.style.display = 'none';
    }, 4000);
};

// ==========================================
// API HELPER
// ==========================================

const api = async (path, options = {}) => {

    const headers = {
        ...(options.headers || {})
    };

    if (!(options.body instanceof FormData)) {
        headers['Content-Type'] = 'application/json';
    }

    const res = await fetch(path, {
        ...options,
        headers
    });

    const data = await res.json().catch(() => ({}));

    if (!res.ok) {
        const detail =
            data.detail || data.message || 'Request failed';

        throw Error(
            typeof detail === 'string'
                ? detail
                : JSON.stringify(detail)
        );
    }

    return data;
};

// ==========================================
// NAVIGATION
// ==========================================

function view(name) {

    ['chat', 'docs', 'approval', 'admin'].forEach(x => {

        $(x + 'View').classList.toggle(
            'hidden',
            x !== name
        );

        $(x + 'Tab').classList.toggle(
            'active',
            x === name
        );
    });

    $('heading').textContent = {
        chat: "Ask your organization's knowledge",
        docs: 'Document management',
        approval: 'Approval requests',
        admin: 'Operational overview'
    }[name];

    if (name === 'docs') loadDocs();
    if (name === 'admin') loadMetrics();
    if (name === 'approval') loadApprovals();
}

$('chatTab').onclick = () => view('chat');
$('docsTab').onclick = () => view('docs');
$('adminTab').onclick = () => view('admin');
$('approvalTab').onclick = () => view('approval');

$('refreshApprovals').onclick = loadApprovals;

// ==========================================
// CHAT MESSAGES
// ==========================================

function addMessage(content, kind, sources = []) {

    const el = document.createElement('div');

    el.className = 'message ' + kind;
    el.textContent = content;

    if (sources.length) {

        const wrap = document.createElement('div');
        wrap.className = 'sources';

        sources.forEach(s => {

            const d = document.createElement('details');

            const title = document.createElement('summary');

            title.textContent =
                `[${s.index}] ${s.title} — page ${s.page}`;

            const excerpt = document.createElement('p');
            excerpt.textContent = s.excerpt;

            d.append(title, excerpt);
            wrap.append(d);
        });

        el.append(wrap);

        const feedback = document.createElement('button');

        feedback.textContent = '👍 Helpful';

        feedback.onclick = async () => {
            try {
                await api('/api/feedback', {
                    method: 'POST',
                    body: JSON.stringify({ rating: 1 })
                });

                toast('Feedback saved');

            } catch (e) {
                toast(e.message);
            }
        };

        el.append(feedback);
    }

    $('messages').append(el);

    $('messages').scrollTo({
        top: $('messages').scrollHeight,
        behavior: 'smooth'
    });
}

// ==========================================
// CHAT SUBMISSION
// ==========================================

$('chatForm').onsubmit = async e => {

    e.preventDefault();

    const q = $('question').value.trim();

    if (!q) return;

    addMessage(q, 'user');

    $('question').value = '';

    addMessage(
        'Searching approved documents...',
        'assistant'
    );

    const loading = $('messages').lastElementChild;

    try {

        const r = await api('/api/chat', {
            method: 'POST',
            body: JSON.stringify({
                question: q,
                conversation_id: conversationId
            })
        });

        loading.remove();

        addMessage(
            r.answer,
            'assistant',
            r.sources || []
        );

        if (
            r.status === 'pending_approval' ||
            r.status === 'pending'
        ) {

            const btn = document.createElement('button');

            btn.textContent = 'Review approval request →';

            btn.onclick = () => view('approval');

            $('messages').lastElementChild.append(btn);
        }

    } catch (err) {

        loading.textContent = err.message;
    }
};

// ==========================================
// SUGGESTED QUESTIONS
// ==========================================

document.querySelectorAll('[data-q]').forEach(b => {

    b.onclick = () => {

        $('question').value = b.dataset.q;
        $('question').focus();
    };
});

// ==========================================
// LOAD DOCUMENTS
// ==========================================

async function loadDocs() {

    try {

        const r = await api('/api/documents');

        $('docs').replaceChildren(
            ...r.documents.map(d => {

                const row = document.createElement('div');

                row.textContent =
                    `${d.title} — ${d.status} (v${d.current_version})`;

                return row;
            })
        );

    } catch (e) {

        $('docs').textContent = e.message;
    }
}

// ==========================================
// DOCUMENT UPLOAD + INGESTION
// LOCAL STORAGE + GEMINI + PINECONE
// NO AWS / NO S3
// ==========================================

$('uploadForm').onsubmit = async e => {

    e.preventDefault();

    const fileInput = $('file');
    const f = fileInput.files[0];

    if (!f) {
        toast('Please select a file first');
        return;
    }

    // Maximum file size: 10 MB
    if (f.size > 10485760) {
        toast('Maximum file size is 10 MB');
        return;
    }

    // Supported formats
    const allowedExtensions = [
        '.pdf',
        '.docx',
        '.txt',
        '.md'
    ];

    const extension = f.name
        .substring(f.name.lastIndexOf('.'))
        .toLowerCase();

    if (!allowedExtensions.includes(extension)) {
        toast('Only PDF, DOCX, TXT and MD files are supported');
        return;
    }

    const uploadButton = $('uploadForm').querySelector(
        'button[type="submit"]'
    );

    if (uploadButton) {
        uploadButton.disabled = true;
    }

    try {

        // STEP 1: Upload actual file
        toast('Uploading document...');

        const formData = new FormData();
        formData.append('file', f);

        const uploaded = await api('/api/documents/uploads', {
            method: 'POST',
            body: formData
        });

        if (!uploaded.document_id) {
            throw Error('Document ID missing from server response');
        }

        // STEP 2: Trigger ingestion
        toast('Upload successful. Starting ingestion...');

        const result = await api('/api/documents/complete', {
            method: 'POST',
            body: JSON.stringify({
                document_id: uploaded.document_id
            })
        });

        // STEP 3: Verify status
        if (result.status !== 'ready') {
            throw Error(
                result.message || 'Document ingestion is incomplete'
            );
        }

        // STEP 4: Success
        toast('Document indexed successfully in Pinecone!');

        fileInput.value = '';

        await loadDocs();

    } catch (err) {

        console.error('Upload/ingestion error:', err);

        toast('Upload/processing failed: ' + err.message);

        await loadDocs();

    } finally {

        if (uploadButton) {
            uploadButton.disabled = false;
        }
    }
};

// ==========================================
// ADMIN METRICS
// ==========================================

async function loadMetrics() {

    try {

        $('metrics').textContent = JSON.stringify(
            await api('/api/admin/metrics'),
            null,
            2
        );

        $('guardrailMetrics').textContent = JSON.stringify(
            await api('/api/admin/guardrails'),
            null,
            2
        );

    } catch (e) {

        $('metrics').textContent = e.message;
    }
}

// ==========================================
// APPROVAL WORKFLOW
// ==========================================

async function loadApprovals() {

    const root = $('approvalList');

    root.textContent = 'Loading approvals...';

    try {

        const response = await api('/api/approvals');

        if (!Array.isArray(response.approvals)) {
            throw Error('Approvals list missing');
        }

        const approvals = response.approvals;

        const pending = approvals.filter(
            a => String(a.status).trim().toLowerCase() === 'pending'
        ).length;

        $('approvalSummary').textContent =
            `${pending} pending · ${approvals.length} total (most recent 100)`;

        root.replaceChildren();

        if (!approvals.length) {

            root.textContent = 'No approval requests yet.';
            return;
        }

        for (const a of approvals) {

            const card = document.createElement('article');

            card.className = 'approval-card';

            const header = document.createElement('div');

            header.className = 'approval-header';

            const title = document.createElement('strong');

            title.textContent = a.question;

            const badge = document.createElement('span');

            badge.className = 'approval-status ' + a.status;
            badge.textContent = a.status;

            header.append(title, badge);
            card.append(header);

            const meta = document.createElement('p');

            meta.textContent =
                `Requested by ${a.requester} · ${new Date(a.created_at).toLocaleString()}`;

            card.append(meta);

            if (
                String(a.status).trim().toLowerCase() === 'pending'
            ) {

                const actions = document.createElement('div');

                actions.className = 'approval-actions';

                for (const [label, approve] of [
                    ['Approve', true],
                    ['Reject', false]
                ]) {

                    const button = document.createElement('button');

                    button.textContent = label;

                    button.className = approve
                        ? 'approve-button'
                        : 'reject-button';

                    button.onclick = async () => {

                        const decision = approve
                            ? 'approve'
                            : 'reject';

                        if (!confirm(
                            `Are you sure you want to ${decision} this request?`
                        )) return;

                        button.disabled = true;

                        try {

                            const r = await api(
                                `/api/approvals/${encodeURIComponent(a.id)}/decision`,
                                {
                                    method: 'POST',
                                    body: JSON.stringify({ approve })
                                }
                            );

                            toast(
                                `Request ${r.status}. No action executed.`
                            );

                            await loadApprovals();

                        } catch (e) {

                            toast(e.message);
                            button.disabled = false;
                        }
                    };

                    actions.append(button);
                }

                card.append(actions);

            } else {

                const info = document.createElement('p');

                info.textContent =
                    `Reviewed by ${a.reviewer || 'unknown'} · ` +
                    `${a.reviewed_at ? new Date(a.reviewed_at).toLocaleString() : ''} · No action executed`;

                card.append(info);
            }

            root.append(card);
        }

    } catch (e) {

        root.textContent =
            `Unable to load approvals: ${e.message}`;

        console.error('Approvals loading failed:', e);
    }
}
