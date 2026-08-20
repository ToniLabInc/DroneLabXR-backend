const socket = io();

const config = window.DASHBOARD_CONFIG || {};
const username = config.userDisplayName || 'professor';
const token = localStorage.getItem('dlxr_token') || null;

let knownBootId = null;
let activeRoom = null;
let joinedOnce = false;

function setConnectionStatus(text, tone) {
    const status = document.getElementById('connectionStatus');
    if (!status) return;

    const classMap = {
        ok: 'text-emerald-600 dark:text-emerald-400',
        warn: 'text-amber-600 dark:text-amber-400',
        bad: 'text-rose-600 dark:text-rose-400',
    };
    const color = classMap[tone] || classMap.ok;
    status.className = `text-xs font-medium flex items-center gap-1 ${color}`;
    status.innerHTML = `<span class="w-1.5 h-1.5 rounded-full bg-current"></span>${text}`;
}

function clearChatForSession(sessionLabel) {
    const chat = document.getElementById('chat');
    if (!chat) return;
    chat.innerHTML = `
        <div class="text-xs text-slate-500 dark:text-slate-400 text-center py-2">
            Connected to ${sessionLabel}. Messages for other sessions are hidden.
        </div>
    `;
}

function appendMessage(data) {
    if (!data || typeof data.msg !== 'string') return;
    if (data.room && activeRoom && data.room !== activeRoom) return;

    const chat = document.getElementById('chat');
    if (!chat) return;

    const now = new Date();
    const time = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    const isSelf = data.msg.startsWith(`${username}:`);
    const isSystemMsg = !data.msg.includes(':');

    let bubbleHtml = '';
    if (isSystemMsg) {
        bubbleHtml = `
            <div class="chat-bubble text-[12px] text-slate-500 dark:text-slate-400 text-center italic my-1.5 flex items-center justify-center gap-2">
                <span class="h-px w-8 bg-slate-300 dark:bg-slate-700"></span>
                ${data.msg}
                <span class="h-px w-8 bg-slate-300 dark:bg-slate-700"></span>
            </div>
        `;
    } else {
        const splitAt = data.msg.indexOf(':');
        const senderName = splitAt >= 0 ? data.msg.substring(0, splitAt).trim() : 'user';
        const msgText = splitAt >= 0 ? data.msg.substring(splitAt + 1).trim() : data.msg;

        const bubbleColor = isSelf
            ? 'bg-indigo-100 dark:bg-indigo-900/60 border-indigo-200 dark:border-indigo-700 text-indigo-900 dark:text-indigo-100 self-end rounded-br-sm'
            : 'bg-white dark:bg-gray-700 border-gray-200 dark:border-gray-600 text-gray-800 dark:text-gray-200 self-start rounded-bl-sm';

        bubbleHtml = `
            <div class="chat-bubble max-w-[85%] rounded-xl px-3.5 py-2 shadow-sm border ${bubbleColor}">
                <div class="flex items-baseline justify-between gap-3 mb-0.5">
                    <p class="text-[11px] opacity-60 font-semibold uppercase tracking-wide">${senderName}</p>
                    <p class="text-[10px] opacity-40 tabular-nums">${time}</p>
                </div>
                <p class="text-[14px] leading-relaxed break-words">${msgText}</p>
            </div>
        `;
    }

    chat.insertAdjacentHTML('beforeend', bubbleHtml);
    chat.scrollTop = chat.scrollHeight;
}

socket.on('connect', () => {
    setConnectionStatus('Connected', 'ok');
});

socket.on('disconnect', () => {
    setConnectionStatus('Disconnected', 'bad');
});

socket.on('connect_error', () => {
    setConnectionStatus('Connection Error', 'bad');
});

socket.on('server_boot', (data) => {
    if (knownBootId === null) {
        knownBootId = data.boot_id;
    } else if (knownBootId !== data.boot_id) {
        window.location.reload();
    }
});

socket.on('room_switched', () => {
    setConnectionStatus('Connected', 'ok');
});

socket.on('message', (data) => {
    appendMessage(data);
});

function setActiveRoom(roomName, sessionLabel) {
    if (!roomName || roomName === activeRoom) return;

    const previousRoom = activeRoom;
    activeRoom = roomName;
    clearChatForSession(sessionLabel || roomName);

    if (!joinedOnce) {
        socket.emit('join', { room: activeRoom, username, token });
        joinedOnce = true;
    } else {
        socket.emit('switch_room', {
            old_room: previousRoom,
            new_room: activeRoom,
            token,
        });
    }

    setConnectionStatus('Connected', 'ok');
}

function sendMessage() {
    const msgInput = document.getElementById('msg');
    if (!msgInput) return;

    const msg = msgInput.value.trim();
    if (!msg || !activeRoom) return;

    socket.emit('send_message', { room: activeRoom, msg, username, token });
    msgInput.value = '';
    msgInput.focus();
}

window.sendMessage = sendMessage;
window.DLXR_CHAT = {
    setActiveRoom,
    getActiveRoom: () => activeRoom,
};