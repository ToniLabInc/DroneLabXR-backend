/* Session chat (Socket.IO). The browser is authenticated by its HttpOnly cookie. */
(function () {
    'use strict';

    const socket = io();
    let activeRoom = null;
    let activeSessionId = null;

    function escapeHtml(text) {
        const div = document.createElement('div');
        div.textContent = text == null ? '' : String(text);
        return div.innerHTML;
    }

    function setStatus(text, tone) {
        const el = document.getElementById('connectionStatus');
        if (!el) return;
        const tones = { ok: 'text-emerald-600 dark:text-emerald-400', bad: 'text-rose-600 dark:text-rose-400' };
        el.className = `text-xs font-medium flex items-center gap-1 ${tones[tone] || tones.ok}`;
        el.innerHTML = `<span class="w-1.5 h-1.5 rounded-full bg-current"></span>${escapeHtml(text)}`;
    }

    function timeLabel(iso) {
        const date = iso ? new Date(iso) : new Date();
        return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    }

    function appendMessage({ sender, role, text, sentAt, system }) {
        const chat = document.getElementById('chat');
        if (!chat) return;
        let html;
        if (system) {
            html = `<div class="chat-bubble text-xs text-slate-500 dark:text-slate-400 text-center italic my-1">${escapeHtml(text)}</div>`;
        } else {
            const mine = role === 'instructor';
            const color = mine
                ? 'bg-indigo-100 dark:bg-indigo-900/60 border-indigo-200 dark:border-indigo-700 self-end rounded-br-sm'
                : 'bg-white dark:bg-gray-700 border-gray-200 dark:border-gray-600 self-start rounded-bl-sm';
            html = `
                <div class="chat-bubble max-w-[85%] rounded-xl px-3.5 py-2 shadow-sm border ${color}">
                    <div class="flex items-baseline justify-between gap-3 mb-0.5">
                        <p class="text-[11px] opacity-60 font-semibold uppercase tracking-wide">${escapeHtml(sender)}</p>
                        <p class="text-[10px] opacity-40 tabular-nums">${escapeHtml(timeLabel(sentAt))}</p>
                    </div>
                    <p class="text-sm leading-relaxed break-words">${escapeHtml(text)}</p>
                </div>`;
        }
        chat.insertAdjacentHTML('beforeend', html);
        chat.scrollTop = chat.scrollHeight;
    }

    async function loadHistory(sessionId) {
        const chat = document.getElementById('chat');
        chat.innerHTML = '';
        try {
            const response = await fetch(`/api/sessions/${sessionId}/chat`);
            if (!response.ok) return;
            const messages = await response.json();
            if (sessionId !== activeSessionId) return;
            messages.forEach((m) => appendMessage({
                sender: m.sender_name, role: m.sender_role, text: m.message, sentAt: m.created_at,
            }));
            if (!messages.length) appendMessage({ system: true, text: 'No messages yet.' });
        } catch (err) {
            console.warn('[chat] history not loaded', err);
        }
    }

    function setSession(sessionId) {
        const room = sessionId ? `session_${sessionId}` : null;
        if (room === activeRoom) return;
        const previous = activeRoom;
        activeRoom = room;
        activeSessionId = sessionId;
        if (!room) return;
        socket.emit('switch_room', { old_room: previous, new_room: room });
        loadHistory(sessionId);
    }

    function sendMessage() {
        const input = document.getElementById('msg');
        const text = input.value.trim();
        if (!text || !activeRoom) return;
        socket.emit('send_message', { room: activeRoom, msg: text });
        input.value = '';
        input.focus();
    }

    socket.on('connect', () => {
        setStatus('Connected', 'ok');
        if (activeRoom) socket.emit('join', { room: activeRoom });
    });
    socket.on('disconnect', () => setStatus('Disconnected', 'bad'));
    socket.on('connect_error', () => setStatus('Connection error', 'bad'));
    socket.on('chat_error', (data) => appendMessage({ system: true, text: data.error }));
    socket.on('message', (data) => {
        if (!data || data.room !== activeRoom) return;
        if (data.system) {
            appendMessage({ system: true, text: data.msg });
        } else {
            appendMessage({ sender: data.sender, role: data.sender_role, text: data.text, sentAt: data.sent_at });
        }
    });

    document.addEventListener('DOMContentLoaded', () => {
        document.getElementById('sendBtn').addEventListener('click', sendMessage);
        document.getElementById('msg').addEventListener('keydown', (event) => {
            if (event.key === 'Enter') sendMessage();
        });
    });

    window.DLXR_CHAT = { setSession, escapeHtml };
})();
