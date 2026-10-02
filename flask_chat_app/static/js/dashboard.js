/* Supervisor dashboard: session list, selected session, live video, Moodle session check. */
(function () {
    'use strict';

    const cfg = window.DASHBOARD_CONFIG;
    const escapeHtml = (text) => window.DLXR_CHAT.escapeHtml(text);
    const state = {
        sessions: [],
        lastPayload: '',
        selectedId: new URL(window.location.href).searchParams.get('session'),
        showTests: false,
        player: null,
        playerFor: null,
    };

    function formatDate(iso) {
        if (!iso) return '-';
        const date = new Date(iso);
        return Number.isNaN(date.getTime()) ? '-' : date.toLocaleString([], {
            month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit',
        });
    }

    function selected() {
        return state.sessions.find((s) => s.id === state.selectedId) || null;
    }

    // "Live" only if the headset sent something recently; an open session without traffic is "Idle".
    const LIVE_WINDOW_MS = 60000;
    function isReceiving(session) {
        if (!session.active || !session.last_activity_at) return false;
        return Date.now() - Date.parse(session.last_activity_at) < LIVE_WINDOW_MS;
    }

    function badge(text, classes) {
        return `<span class="inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] uppercase tracking-wider font-semibold ${classes}">${text}</span>`;
    }

    function renderList() {
        const list = document.getElementById('sessionList');
        if (!state.sessions.length) {
            list.innerHTML = `<div class="rounded-lg border border-dashed border-slate-300 dark:border-slate-700 p-4 text-sm text-slate-500 dark:text-slate-400">
                No sessions yet. A session appears when a learner starts a mission in the game.</div>`;
            return;
        }
        list.innerHTML = state.sessions.map((s) => {
            const isSelected = s.id === state.selectedId;
            const frame = isSelected
                ? 'ring-2 ring-indigo-500 border-indigo-400 bg-indigo-50 dark:bg-indigo-950/40'
                : 'border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900/40 hover:border-indigo-300';
            let stateBadge;
            if (!s.active) stateBadge = badge(escapeHtml(s.outcome || 'ended'), 'bg-slate-100 text-slate-700 border-slate-200 dark:bg-slate-800 dark:text-slate-300');
            else if (isReceiving(s)) stateBadge = badge('Live', 'bg-emerald-100 text-emerald-800 border-emerald-200 dark:bg-emerald-900/40 dark:text-emerald-300');
            else stateBadge = badge('Idle', 'bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-900/30 dark:text-amber-300');
            const badges = [
                stateBadge,
                s.video_live ? badge('Video', 'bg-rose-100 text-rose-700 border-rose-200 dark:bg-rose-900/40 dark:text-rose-300') : '',
                s.is_synthetic ? badge('Test', 'bg-amber-100 text-amber-800 border-amber-200') : '',
            ].join(' ');
            return `
                <button type="button" data-session-id="${escapeHtml(s.id)}"
                    class="session-item text-left w-full rounded-lg border p-3 transition-all ${frame}">
                    <div class="flex items-start justify-between gap-2">
                        <p class="text-sm font-semibold truncate text-slate-800 dark:text-slate-100">${escapeHtml(s.learner_id)}</p>
                        <span class="flex gap-1 shrink-0">${badges}</span>
                    </div>
                    <div class="mt-1 text-xs text-slate-500 dark:text-slate-400">
                        Mission ${escapeHtml(s.mission_id)} &middot; ${formatDate(s.started_at)}
                        ${s.score != null ? `&middot; score ${escapeHtml(s.score)}` : ''}
                    </div>
                </button>`;
        }).join('');
    }

    function setVideoState(text) {
        document.getElementById('videoState').textContent = text;
        document.getElementById('videoOverlay').classList.toggle('hidden', text === '');
    }

    function showStats(stats) {
        const parts = [];
        if (stats.width) parts.push(`${stats.width}x${stats.height}`);
        if (stats.fps != null) parts.push(`${Math.round(stats.fps)} fps`);
        if (stats.kbps != null) parts.push(`${Math.round(stats.kbps)} kbit/s`);
        if (stats.lossPct != null) parts.push(`loss ${stats.lossPct.toFixed(1)}%`);
        if (stats.rttMs != null) parts.push(`RTT ${Math.round(stats.rttMs)} ms`);
        if (stats.codec) parts.push(stats.codec.replace('video/', ''));
        document.getElementById('videoStats').textContent = parts.join(' | ');
    }

    function stopVideo(message) {
        if (state.player) state.player.stop();
        state.player = null;
        state.playerFor = null;
        document.getElementById('videoStats').textContent = '';
        setVideoState(message);
    }

    function syncVideo() {
        const session = selected();
        const wanted = session && session.active && session.video_live && !document.hidden ? session.id : null;
        if (wanted === state.playerFor) return;
        if (!wanted) {
            if (!session) stopVideo('');
            else if (!session.active) stopVideo('Session ended');
            else if (document.hidden) stopVideo('Paused while the tab is hidden');
            else stopVideo('Waiting for the headset stream...');
            return;
        }
        stopVideo('Connecting...');
        const sessionId = wanted;
        state.playerFor = sessionId;
        state.player = new window.WhepPlayer(document.getElementById('video'), {
            getEndpoint: async () => {
                const response = await fetch(`/api/sessions/${sessionId}/stream-token`, { method: 'POST' });
                if (!response.ok) throw new Error(`stream token ${response.status}`);
                return response.json();
            },
            onState: (s) => setVideoState({ playing: '', connecting: 'Connecting...', reconnecting: 'Reconnecting...', stopped: '' }[s] ?? ''),
            onStats: showStats,
        });
        state.player.start();
    }

    function renderSelected() {
        const session = selected();
        document.getElementById('sessionEmptyState').classList.toggle('hidden', !!session);
        document.getElementById('sessionWorkspace').classList.toggle('hidden', !session);
        if (!session) {
            window.DLXR_CHAT.setSession(null);
            syncVideo();
            return;
        }
        document.getElementById('selectedSessionTitle').textContent = `${session.learner_id} - Mission ${session.mission_id}`;
        const status = !session.active ? `Ended (${session.outcome || 'unknown'})`
            : (isReceiving(session) ? 'Live now' : 'Open, no data received in the last minute');
        document.getElementById('selectedSessionSubtitle').textContent =
            `${status} | started ${formatDate(session.started_at)}${session.score != null ? ` | score ${session.score}` : ''}`;
        window.DLXR_CHAT.setSession(session.id);
        syncVideo();
    }

    function select(sessionId) {
        state.selectedId = sessionId;
        const url = new URL(window.location.href);
        if (sessionId) url.searchParams.set('session', sessionId); else url.searchParams.delete('session');
        window.history.replaceState({}, '', url.toString());
        renderList();
        renderSelected();
    }

    async function refreshSessions() {
        const status = document.getElementById('sessionListStatus');
        try {
            const response = await fetch(`/api/sessions?limit=100&include_synthetic=${state.showTests}`);
            if (response.status === 401) return showExpired();
            const payload = await response.json();
            if (!response.ok) {
                status.textContent = payload.error || payload.detail || 'Could not load sessions';
                return;
            }
            const signature = JSON.stringify(payload.sessions);
            if (signature !== state.lastPayload) {
                state.lastPayload = signature;
                state.sessions = payload.sessions;
                if (state.selectedId && !selected()) state.selectedId = null;
                if (!state.selectedId) {
                    const live = state.sessions.find((s) => s.active);
                    if (live) state.selectedId = live.id;
                }
                renderList();
                renderSelected();
            }
            status.textContent = `${state.sessions.length} session(s), updated ${new Date().toLocaleTimeString()}`;
        } catch (err) {
            status.textContent = 'Dashboard server not reachable';
        }
    }

    async function deleteSelected() {
        const session = selected();
        if (!session) return;
        if (!window.confirm(`Delete this session of ${session.learner_id} and all its local data (telemetry, video statistics, chat)?`)) return;
        const response = await fetch(`/api/sessions/${session.id}`, { method: 'DELETE' });
        if (!response.ok) {
            const data = await response.json().catch(() => ({}));
            window.alert(`Delete failed: ${data.detail || data.error || response.status}`);
            return;
        }
        state.lastPayload = '';
        select(null);
        refreshSessions();
    }

    function showExpired() {
        stopVideo('');
        const overlay = document.getElementById('session-overlay');
        overlay.classList.remove('hidden');
        overlay.classList.add('flex');
    }

    async function checkMoodleSession() {
        try {
            const response = await fetch('/api/check-session');
            if (response.status === 401) showExpired();
        } catch (err) { /* network hiccup: try again next time */ }
    }

    document.addEventListener('DOMContentLoaded', () => {
        document.getElementById('sessionList').addEventListener('click', (event) => {
            const button = event.target.closest('[data-session-id]');
            if (button) select(button.getAttribute('data-session-id'));
        });
        document.getElementById('refreshSessionsBtn').addEventListener('click', () => { state.lastPayload = ''; refreshSessions(); });
        document.getElementById('deleteSessionBtn').addEventListener('click', deleteSelected);
        document.getElementById('showTests').addEventListener('change', (event) => {
            state.showTests = event.target.checked;
            state.lastPayload = '';
            refreshSessions();
        });
        document.addEventListener('visibilitychange', syncVideo);
        refreshSessions();
        setInterval(refreshSessions, cfg.sessionPollSeconds * 1000);
        setInterval(checkMoodleSession, 30000);
    });
})();
