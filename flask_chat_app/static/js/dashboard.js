/* ============================
   Dashboard UI Logic
   ============================ */

const DASHBOARD_POLL_MS = 30000;

const dashboardState = {
    sessions: [],
    selectedSessionId: null,
    currentStreamKey: null,
};

function parseIsoDate(dateString) {
    if (!dateString) return null;
    const date = new Date(dateString);
    return Number.isNaN(date.getTime()) ? null : date;
}

function formatDate(dateString) {
    const date = parseIsoDate(dateString);
    if (!date) return 'Unknown';
    return date.toLocaleString([], {
        year: 'numeric',
        month: 'short',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
    });
}

function sessionLabel(session) {
    const learner = session.learner_id || 'Unknown learner';
    const mission = session.mission_id != null ? `Mission ${session.mission_id}` : 'Mission n/a';
    return `${learner} - ${mission}`;
}

function setSessionListStatus(text) {
    const status = document.getElementById('sessionListStatus');
    if (status) {
        status.textContent = text;
    }
}

function getSelectedSession() {
    return dashboardState.sessions.find((session) => session.id === dashboardState.selectedSessionId) || null;
}

function renderSessionList() {
    const list = document.getElementById('sessionList');
    if (!list) return;

    if (!dashboardState.sessions.length) {
        list.innerHTML = `
            <div class="rounded-lg border border-dashed border-slate-300 dark:border-slate-700 p-4 text-sm text-slate-500 dark:text-slate-400">
                No sessions yet. Once a player starts the game and creates a session, it will appear here.
            </div>
        `;
        return;
    }

    const items = dashboardState.sessions.map((session) => {
        const activeClass = dashboardState.selectedSessionId === session.id
            ? 'ring-2 ring-indigo-500 border-indigo-400 dark:border-indigo-500 bg-indigo-50 dark:bg-indigo-950/40'
            : 'border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900/40 hover:border-indigo-300 dark:hover:border-indigo-600';

        const stateBadgeClass = session.active
            ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300 border-emerald-200 dark:border-emerald-700'
            : 'bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300 border-slate-200 dark:border-slate-700';

        const score = session.score == null ? 'N/A' : String(session.score);

        return `
            <button type="button"
                data-session-id="${session.id}"
                class="session-item text-left w-full rounded-lg border p-3 transition-all ${activeClass}">
                <div class="flex items-start justify-between gap-2">
                    <div class="min-w-0">
                        <p class="text-sm font-semibold truncate text-slate-800 dark:text-slate-100">${sessionLabel(session)}</p>
                        <p class="text-xs text-slate-500 dark:text-slate-400 mt-0.5">${session.id}</p>
                    </div>
                    <span class="inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] uppercase tracking-wider font-semibold ${stateBadgeClass}">
                        ${session.active ? 'Live' : 'Closed'}
                    </span>
                </div>
                <div class="mt-2 text-xs text-slate-500 dark:text-slate-400 space-y-0.5">
                    <p>Started: ${formatDate(session.started_at)}</p>
                    <p>Score: ${score}</p>
                </div>
            </button>
        `;
    });

    list.innerHTML = items.join('');
}

function configureVideoStream(session) {
    const cfg = window.DASHBOARD_CONFIG || {};
    // Derive the WebRTC port 8889 address from the configured HLS base URL (which uses port 8888)
    let hlsBase = cfg.mediamtxHlsBase || 'http://localhost:8888';
    
    // Only replace hostname if mediamtxHlsBase is configured as localhost/127.0.0.1
    try {
        const url = new URL(hlsBase);
        if (url.hostname === 'localhost' || url.hostname === '127.0.0.1') {
            url.hostname = window.location.hostname;
        }
        hlsBase = url.origin;
    } catch (e) {
        console.error('Failed to parse HLS base URL', e);
    }

    const webrtcBase = hlsBase.replace(':8888', ':8889').replace(/\/$/, '');
    const streamKey = session.stream_key || ('session_' + session.id);
    
    if (dashboardState.currentStreamKey === streamKey) {
        return;
    }
    dashboardState.currentStreamKey = streamKey;

    const iframe = document.getElementById('videoFrame');
    const streamMeta = document.getElementById('streamMeta');

    // Don't load the video iframe for closed/ended sessions — this prevents
    // MediaMTX WebRTC session spam where the iframe retries endlessly against
    // a stream path that no longer exists.
    if (!session.active) {
        if (iframe) {
            iframe.src = '';
        }
        if (streamMeta) {
            streamMeta.textContent = 'Stream ended (session closed)';
        }
        return;
    }

    // Query backend endpoint /api/stream-status/<streamKey> which inspects MediaMTX API
    fetch('/api/stream-status/' + encodeURIComponent(streamKey))
        .then(function(resp) { return resp.json(); })
        .then(function(data) {
            if (data && data.ready) {
                dashboardState.streamActive = true;
                const iframeUrl = webrtcBase + '/' + streamKey + '/?autoplay=true&muted=true&controls=false';
                if (iframe && iframe.src !== iframeUrl) {
                    iframe.src = iframeUrl;
                }
                if (streamMeta) {
                    streamMeta.textContent = 'Live stream active: ' + streamKey;
                }
            } else {
                dashboardState.streamActive = false;
                if (iframe) {
                    iframe.src = '';
                }
                if (streamMeta) {
                    streamMeta.textContent = 'Waiting for headset stream (' + streamKey + ')...';
                }
                // Schedule re-check after 5s if session is still selected
                setTimeout(function() {
                    if (dashboardState.selectedSessionId === session.id) {
                        dashboardState.currentStreamKey = null;
                        configureVideoStream(session);
                    }
                }, 5000);
            }
        })
        .catch(function(err) {
            console.error('Stream status check failed', err);
            if (iframe) {
                iframe.src = '';
            }
            if (streamMeta) {
                streamMeta.textContent = 'Stream status pending (' + streamKey + ')';
            }
        });
}

function renderSelectedSession(session) {
    const empty = document.getElementById('sessionEmptyState');
    const workspace = document.getElementById('sessionWorkspace');
    const title = document.getElementById('selectedSessionTitle');
    const subtitle = document.getElementById('selectedSessionSubtitle');

    if (!session) {
        if (empty) empty.classList.remove('hidden');
        if (workspace) workspace.classList.add('hidden');
        const iframe = document.getElementById('videoFrame');
        if (iframe) {
            iframe.src = '';
        }
        return;
    }

    if (empty) empty.classList.add('hidden');
    if (workspace) workspace.classList.remove('hidden');

    if (title) {
        title.textContent = sessionLabel(session);
    }
    if (subtitle) {
        const stateText = session.active ? 'Live now' : 'Session ended';
        subtitle.textContent = `${stateText} | Started ${formatDate(session.started_at)}`;
    }

    configureVideoStream(session);

    if (window.DLXR_CHAT && typeof window.DLXR_CHAT.setActiveRoom === 'function') {
        const room = session.room || `session_${session.id}`;
        window.DLXR_CHAT.setActiveRoom(room, sessionLabel(session));
    }
}

function pickDefaultSession() {
    const cfg = window.DASHBOARD_CONFIG || {};
    const preferredId = (cfg.initialSessionId || '').trim();
    if (preferredId) {
        const found = dashboardState.sessions.find((session) => session.id === preferredId);
        if (found) return found;
    }

    const active = dashboardState.sessions.find((session) => session.active);
    if (active) return active;
    return dashboardState.sessions[0] || null;
}

function selectSession(sessionId, updateUrl = true) {
    dashboardState.selectedSessionId = sessionId;
    renderSessionList();
    renderSelectedSession(getSelectedSession());

    if (updateUrl && sessionId) {
        const url = new URL(window.location.href);
        if (url.searchParams.get('session_id') !== sessionId) {
            url.searchParams.set('session_id', sessionId);
            window.history.pushState({ sessionId }, '', url.toString());
        }
    }
}

async function handleDeleteSession() {
    const sessionId = dashboardState.selectedSessionId;
    if (!sessionId) {
        alert('No session selected to delete.');
        return;
    }

    if (!confirm('Are you sure you want to permanently delete this session and all its telemetry data? This action cannot be undone.')) {
        return;
    }

    try {
        const response = await fetch(`/api/sessions/${sessionId}`, {
            method: 'DELETE',
            headers: { Accept: 'application/json' },
        });

        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
            alert('Failed to delete session: ' + (data.error || 'Unknown error'));
            return;
        }

        // Successfully deleted. Clear selection and URL query param
        dashboardState.selectedSessionId = null;
        dashboardState.currentStreamKey = null;

        const url = new URL(window.location.href);
        url.searchParams.delete('session_id');
        window.history.pushState({}, '', url.toString());

        await refreshSessionList();
    } catch (err) {
        alert('An error occurred while deleting the session.');
        console.error('[Session Delete] failed', err);
    }
}

// Listen to back/forward browser history navigation
window.addEventListener('popstate', (event) => {
    const url = new URL(window.location.href);
    const sessionId = url.searchParams.get('session_id');
    if (sessionId) {
        selectSession(sessionId, false);
    }
});

window.handleDeleteSession = handleDeleteSession;

async function refreshSessionList() {
    try {
        setSessionListStatus('Refreshing...');
        const response = await fetch('/api/sessions?limit=100&include_completed=true', {
            headers: { Accept: 'application/json' },
        });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) {
            const reason = payload.error || 'Failed to load sessions';
            setSessionListStatus(reason);
            return;
        }

        dashboardState.sessions = Array.isArray(payload.sessions) ? payload.sessions : [];
        renderSessionList();

        if (dashboardState.selectedSessionId) {
            const stillExists = dashboardState.sessions.some((session) => session.id === dashboardState.selectedSessionId);
            if (!stillExists) {
                dashboardState.selectedSessionId = null;
                dashboardState.currentStreamKey = null;
            }
        }

        if (!dashboardState.selectedSessionId && dashboardState.sessions.length) {
            const defaultSession = pickDefaultSession();
            if (defaultSession) {
                selectSession(defaultSession.id, true);
            }
        }

        renderSelectedSession(getSelectedSession());
        const count = dashboardState.sessions.length;
        setSessionListStatus(`${count} session${count === 1 ? '' : 's'} loaded`);
    } catch (err) {
        setSessionListStatus('Unable to fetch sessions');
        console.error('[Sessions] refresh failed', err);
    }
}

function bindSessionListEvents() {
    const list = document.getElementById('sessionList');
    if (!list) return;

    list.addEventListener('click', (event) => {
        const button = event.target.closest('[data-session-id]');
        if (!button) return;
        selectSession(button.getAttribute('data-session-id'));
    });

    const refreshButton = document.getElementById('refreshSessionsBtn');
    if (refreshButton) {
        refreshButton.addEventListener('click', () => {
            refreshSessionList();
        });
    }
}

function handleKeyPress(event) {
    if (event.key === 'Enter') {
        sendMessage();
    }
}

function toggleDarkMode() {
    const html = document.documentElement;
    const toggle = document.getElementById('themeToggle');
    html.classList.toggle('dark');
    const isDark = html.classList.contains('dark');
    if (isDark) {
        html.classList.remove('light');
        localStorage.setItem('theme', 'dark');
        if (toggle) toggle.classList.add('dark');
    } else {
        html.classList.add('light');
        localStorage.setItem('theme', 'light');
        if (toggle) toggle.classList.remove('dark');
    }
}

window.handleKeyPress = handleKeyPress;
window.toggleDarkMode = toggleDarkMode;

document.addEventListener('DOMContentLoaded', () => {
    bindSessionListEvents();
    refreshSessionList();
    window.setInterval(refreshSessionList, DASHBOARD_POLL_MS);
});
