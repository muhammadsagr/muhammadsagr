'use strict';

/*
 * Browser side of the chat. It talks to the Java server over one WebSocket,
 * using the STOMP protocol (library: @stomp/stompjs).
 *
 *   We SEND to:            /app/chat.join, /app/chat.send, /app/chat.typing
 *   We SUBSCRIBE to:       /topic/public   every chat message (broadcast)
 *                          /topic/users    the list of online users
 *                          /topic/typing   who is typing
 *                          /user/queue/joined, /user/queue/errors   private replies to us only
 */

const $ = (id) => document.getElementById(id);

const el = {
    loginScreen: $('login-screen'),
    loginForm: $('login-form'),
    usernameInput: $('username'),
    joinBtn: $('join-btn'),
    loginError: $('login-error'),
    chatScreen: $('chat-screen'),
    status: $('status'),
    leaveBtn: $('leave-btn'),
    userList: $('user-list'),
    userCount: $('user-count'),
    messages: $('messages'),
    typing: $('typing'),
    messageForm: $('message-form'),
    messageInput: $('message-input'),
    sendBtn: $('send-btn'),
    toast: $('toast'),
};

const state = {
    client: null,
    username: null,      // the name we asked for / were given
    joined: false,       // true once the server confirmed our join
    pending: [],         // public messages that arrived before the join was confirmed
    seenIds: new Set(),  // so a message is never shown twice (history + live, reconnects)
    typers: new Map(),   // username -> timeout id
    unread: 0,
};

const TYPING_IDLE_MS = 2500;     // stop "typing…" after this much silence
const TYPING_RESEND_MS = 2000;   // don't tell the server more often than this
let typingIdleTimer = null;
let lastTypingSent = 0;

// ---------------------------------------------------------------- connection

function connect(username) {
    state.username = username;
    state.joined = false;
    state.pending = [];

    const protocol = location.protocol === 'https:' ? 'wss' : 'ws';
    const client = new StompJs.Client({
        brokerURL: `${protocol}://${location.host}/ws`,
        reconnectDelay: 3000,          // reconnect automatically if the server restarts
        heartbeatIncoming: 10000,
        heartbeatOutgoing: 10000,
    });

    client.onConnect = () => {
        setStatus('online', 'متصل');
        client.subscribe('/user/queue/joined', (frame) => onJoined(JSON.parse(frame.body)));
        client.subscribe('/user/queue/errors', (frame) => onServerError(JSON.parse(frame.body)));
        client.subscribe('/topic/public', (frame) => onPublicMessage(JSON.parse(frame.body)));
        client.subscribe('/topic/users', (frame) => renderUsers(JSON.parse(frame.body)));
        client.subscribe('/topic/typing', (frame) => onTyping(JSON.parse(frame.body)));
        // After a reconnect this joins again under the same name.
        state.joined = false;
        client.publish({ destination: '/app/chat.join', body: JSON.stringify({ username }) });
    };

    client.onWebSocketClose = () => {
        if (state.client !== client) return;
        setComposerEnabled(false);
        if (state.joined) {
            setStatus('offline', 'انقطع الاتصال… جارٍ إعادة المحاولة');
        } else if (!el.loginScreen.classList.contains('hidden')) {
            el.loginError.textContent = 'تعذّر الاتصال بالخادم. هل الخادم يعمل؟';
            el.joinBtn.disabled = false;
        }
    };

    client.onStompError = (frame) => {
        console.error('STOMP error', frame.headers.message, frame.body);
    };

    state.client = client;
    client.activate();
}

function disconnect() {
    if (state.client) {
        const client = state.client;
        state.client = null;
        client.deactivate();
    }
    state.joined = false;
}

// ---------------------------------------------------------------- incoming

function onJoined(result) {
    state.joined = true;
    state.username = result.username;
    showChatScreen();
    result.history.forEach(renderMessage);
    state.pending.forEach(renderMessage);
    state.pending = [];
    setComposerEnabled(true);
    el.messageInput.focus();
}

function onPublicMessage(message) {
    if (!state.joined) {
        state.pending.push(message);   // wait for history first, to keep the order right
        return;
    }
    renderMessage(message);
    if (document.hidden && message.type === 'CHAT') {
        state.unread++;
        document.title = `(${state.unread}) دردشة لحظية`;
    }
}

function onServerError(error) {
    if (!state.joined) {
        // Join was refused (bad or taken name): go back to the login screen.
        disconnect();
        showLoginScreen();
        el.loginError.textContent = error.message;
        return;
    }
    showToast(error.message);
}

function onTyping({ username, typing }) {
    if (username === state.username) return;
    clearTimeout(state.typers.get(username));
    if (typing) {
        // Forget a typer automatically, in case their "stopped" event is lost.
        state.typers.set(username, setTimeout(() => {
            state.typers.delete(username);
            renderTyping();
        }, 6000));
    } else {
        state.typers.delete(username);
    }
    renderTyping();
}

// ---------------------------------------------------------------- outgoing

function sendMessage(text) {
    if (!state.client?.connected || !state.joined) return;
    state.client.publish({ destination: '/app/chat.send', body: JSON.stringify({ content: text }) });
    clearTimeout(typingIdleTimer);
    lastTypingSent = 0;
}

function sendTyping(typing) {
    if (!state.client?.connected || !state.joined) return;
    state.client.publish({ destination: '/app/chat.typing', body: JSON.stringify({ typing }) });
}

function onUserTyping() {
    const now = Date.now();
    if (now - lastTypingSent > TYPING_RESEND_MS) {
        sendTyping(true);
        lastTypingSent = now;
    }
    clearTimeout(typingIdleTimer);
    typingIdleTimer = setTimeout(() => {
        sendTyping(false);
        lastTypingSent = 0;
    }, TYPING_IDLE_MS);
}

// ---------------------------------------------------------------- rendering
// Every piece of user text goes through textContent, never innerHTML,
// so a message like <script>…</script> is shown as plain text and cannot run.

const timeFormat = new Intl.DateTimeFormat('ar', { hour: '2-digit', minute: '2-digit' });

function renderMessage(message) {
    if (state.seenIds.has(message.id)) return;
    state.seenIds.add(message.id);

    const li = document.createElement('li');
    if (message.type === 'CHAT') {
        li.className = 'msg' + (message.sender === state.username ? ' mine' : '');
        const meta = document.createElement('div');
        meta.className = 'meta';
        const sender = document.createElement('span');
        sender.className = 'sender';
        sender.textContent = message.sender;
        const time = document.createElement('time');
        time.dateTime = message.timestamp;
        time.textContent = timeFormat.format(new Date(message.timestamp));
        meta.append(sender, time);
        const body = document.createElement('div');
        body.dir = 'auto';   // Arabic reads right-to-left, English left-to-right
        body.textContent = message.content;
        li.append(meta, body);
    } else {
        li.className = 'event';
        li.textContent = message.type === 'JOIN'
            ? `${message.sender} دخل الغرفة`
            : `${message.sender} غادر الغرفة`;
    }

    const nearBottom = el.messages.scrollHeight - el.messages.scrollTop - el.messages.clientHeight < 80;
    el.messages.appendChild(li);
    if (nearBottom || message.sender === state.username) {
        el.messages.scrollTop = el.messages.scrollHeight;
    }
}

function renderUsers(users) {
    el.userList.replaceChildren(...users.map((name) => {
        const li = document.createElement('li');
        li.textContent = name === state.username ? `${name} (أنت)` : name;
        if (name === state.username) li.className = 'me';
        return li;
    }));
    el.userCount.textContent = users.length;
}

function renderTyping() {
    const names = [...state.typers.keys()];
    if (names.length === 0) el.typing.textContent = '';
    else if (names.length === 1) el.typing.textContent = `${names[0]} يكتب الآن…`;
    else if (names.length <= 3) el.typing.textContent = `${names.join('، ')} يكتبون الآن…`;
    else el.typing.textContent = 'عدة أشخاص يكتبون الآن…';
}

function setStatus(kind, text) {
    el.status.className = `status ${kind}`;
    el.status.textContent = text;
}

function setComposerEnabled(enabled) {
    el.messageInput.disabled = !enabled;
    el.sendBtn.disabled = !enabled;
}

function showChatScreen() {
    el.loginScreen.classList.add('hidden');
    el.chatScreen.classList.remove('hidden');
}

function showLoginScreen() {
    el.chatScreen.classList.add('hidden');
    el.loginScreen.classList.remove('hidden');
    el.joinBtn.disabled = false;
    el.messages.replaceChildren();
    el.userList.replaceChildren();
    el.typing.textContent = '';
    state.seenIds.clear();
    state.typers.forEach(clearTimeout);
    state.typers.clear();
    el.usernameInput.focus();
}

let toastTimer = null;
function showToast(text) {
    el.toast.textContent = text;
    el.toast.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.toast.classList.add('hidden'), 3500);
}

// ---------------------------------------------------------------- UI events

el.loginForm.addEventListener('submit', (e) => {
    e.preventDefault();
    const name = el.usernameInput.value.trim();
    if (name.length < 2) {
        el.loginError.textContent = 'الاسم قصير جداً';
        return;
    }
    el.loginError.textContent = '';
    el.joinBtn.disabled = true;
    setStatus('', 'جارٍ الاتصال…');
    connect(name);
});

el.messageForm.addEventListener('submit', (e) => {
    e.preventDefault();
    const text = el.messageInput.value.trim();
    if (!text) return;
    sendMessage(text);
    el.messageInput.value = '';
});

el.messageInput.addEventListener('input', () => {
    if (el.messageInput.value.trim()) onUserTyping();
});

el.leaveBtn.addEventListener('click', () => {
    disconnect();
    showLoginScreen();
});

document.addEventListener('visibilitychange', () => {
    if (!document.hidden) {
        state.unread = 0;
        document.title = 'دردشة لحظية';
    }
});

el.usernameInput.focus();
