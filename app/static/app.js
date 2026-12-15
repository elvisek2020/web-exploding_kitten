'use strict';
// =========================================================================
// Stav klienta (pravdu drží server - klient jen zobrazuje)
// =========================================================================
let ws = null;
let playerId = null;
let playerName = null;
let token = null;
let currentLobbyId = null;
let currentRoomState = null;
let currentGameState = null;
let isSpectator = false;
let pingInterval = null;
// Prodleva před dalším pokusem o připojení (1 s → 2 s → … → 30 s)
let reconnectDelay = 1000;
let pendingInvite = null;
// Volba z úvodní stránky (založit místnost, hra proti botům), která se pošle hned po přihlášení
let pendingStart = null;
// Místnost se zakládá - seznam místností se mezitím neukazuje
let awaitingRoom = false;
// Obnovení hry po zavření nebo pádu prohlížeče (token z localStorage)
let resumeMode = false;

const WS_CLOSE_REPLACED = 4001;
const WS_CLOSE_ORIGIN_REJECTED = 4003;
const WS_CLOSE_TOO_MANY_CONNECTIONS = 4029;
const TOKEN_ERROR_CODES = ['token_required', 'invalid_token', 'token_expired'];

// Odpočty: lokální čas (performance.now) konce a celková délka
const timers = { action: null, choice: null, turn: null };
let timerLoop = null;

// Kombinace karet
let comboMode = false;
const comboSelection = new Set();
// Výběr cíle (Tohle si vezmu, kombinace)
let targetRequest = null;
// Otevřená volba (aby se modal při každém game_state nepřekresloval)
let openChoiceKey = null;

const gameLog = [];
const MAX_HISTORY = 300;
const MAX_CHAT_MESSAGES = 6;
let lastTurnOwner = null;
let titleBlink = null;
const baseTitle = document.title;

const isAdminPage = document.body.classList.contains('admin-page');

const CARD_NAMES = {
    EXPLODING_KITTEN: 'Výbušné koťátko', DEFUSE: 'Zneškodni', SKIP: 'Přeskoč',
    ATTACK: 'Zaútoč', SHUFFLE: 'Zamíchej', SEE_FUTURE: 'Pohlédni do budoucnosti',
    FAVOR: 'Tohle si vezmu', NOPE: 'Nené', REVERSE: 'Změna směru',
    CAT_MOUREK: 'Kocour Mourek', CAT_MICKA: 'Kočka Micka', CAT_SMUDLA: 'Kocour Šmudla',
    CAT_PACKA: 'Kočka Packa', CAT_FOUSEK: 'Kocour Fousek',
};
const CARD_ORDER = ['DEFUSE', 'NOPE', 'SKIP', 'ATTACK', 'REVERSE', 'SHUFFLE', 'SEE_FUTURE', 'FAVOR',
    'CAT_MOUREK', 'CAT_MICKA', 'CAT_SMUDLA', 'CAT_PACKA', 'CAT_FOUSEK'];
const SOLO_CARDS = ['SKIP', 'ATTACK', 'SHUFFLE', 'SEE_FUTURE', 'FAVOR', 'REVERSE'];

// =========================================================================
// Zvuk
// =========================================================================
let soundOn = true;
let audioUnlocked = false;
let audioCtx = null;
try { soundOn = localStorage.getItem('sound') !== 'off'; } catch (e) { /* ignore */ }

document.addEventListener('pointerdown', () => { audioUnlocked = true; }, { once: true });
document.addEventListener('keydown', () => { audioUnlocked = true; }, { once: true });

function playSound(soundName) {
    if (!audioUnlocked || !soundOn) return;
    try {
        const audio = new Audio(`/static/sounds/${soundName}.mp3`);
        audio.volume = 0.7;
        audio.addEventListener('error', () => {
            if (!audio.src.endsWith('.wav')) { audio.src = `/static/sounds/${soundName}.wav`; audio.load(); audio.play().catch(() => {}); }
        }, { once: true });
        audio.play().catch(() => {});
    } catch (e) { /* ignore */ }
}

// Krátké pípnutí (upozornění na tah) přes Web Audio - bez souboru
function beep(freq = 880, duration = 0.15) {
    if (!audioUnlocked || !soundOn) return;
    try {
        audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
        const osc = audioCtx.createOscillator();
        const gain = audioCtx.createGain();
        osc.frequency.value = freq;
        gain.gain.setValueAtTime(0.15, audioCtx.currentTime);
        gain.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + duration);
        osc.connect(gain).connect(audioCtx.destination);
        osc.start();
        osc.stop(audioCtx.currentTime + duration);
    } catch (e) { /* ignore */ }
}

function updateSoundButton() {
    const btn = document.getElementById('sound-btn');
    if (!btn) return;
    btn.textContent = soundOn ? '🔊' : '🔇';
    btn.title = soundOn ? 'Vypnout zvuk' : 'Zapnout zvuk';
    btn.setAttribute('aria-pressed', soundOn ? 'true' : 'false');
}

// =========================================================================
// Start
// =========================================================================
window.addEventListener('DOMContentLoaded', () => {
    token = storageGet(sessionStorage, 'token');
    playerId = storageGet(sessionStorage, 'player_id');
    if (!token) {
        // Nové okno nebo restart prohlížeče - nabídnout poslední hru
        token = storageGet(localStorage, 'token');
        playerId = storageGet(localStorage, 'player_id');
        resumeMode = !!token;
    }
    playerName = storageGet(sessionStorage, 'player_name') || storageGet(localStorage, 'player_name');

    // Pozvánka: /?room=<id> - po přihlášení se rovnou připojíme
    const params = new URLSearchParams(window.location.search);
    const room = params.get('room');
    if (room && /^[0-9a-f]{4,32}$/.test(room)) {
        pendingInvite = room;
        storageSet(sessionStorage, 'invite_room', room);
        clearInviteFromUrl();
    } else {
        pendingInvite = storageGet(sessionStorage, 'invite_room');
    }
    renderInviteCard();

    const nameInput = document.getElementById('player-name');
    if (playerName && nameInput) nameInput.value = playerName;

    document.body.dataset.screen = visibleScreen() || 'login-screen';
    updateSoundButton();
    initModals();
    initButtons();
    initBotCount();

    if (token && playerId) connectWebSocket();
});

function clearInviteFromUrl() {
    try { window.history.replaceState(null, '', window.location.pathname); } catch (e) { /* ignore */ }
}

// =========================================================================
// WebSocket
// =========================================================================
function send(msg) {
    if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
}

// Session: sessionStorage = identita tohoto okna (přežije reload),
// localStorage = poslední hráč v prohlížeči (přežije zavření nebo pád
// prohlížeče - hra se pak nabídne k obnovení)
function storageGet(storage, key) {
    try { return storage.getItem(key); } catch (e) { return null; }
}

function storageSet(storage, key, value) {
    try { storage.setItem(key, value); } catch (e) { /* ignore */ }
}

function storageRemove(storage, key) {
    try { storage.removeItem(key); } catch (e) { /* ignore */ }
}

function saveSession(newPlayerId, newToken, name) {
    playerId = newPlayerId;
    token = newToken;
    for (const storage of [sessionStorage, localStorage]) {
        storageSet(storage, 'player_id', newPlayerId);
        storageSet(storage, 'token', newToken);
        if (name) storageSet(storage, 'player_name', name);
    }
}

function connectWebSocket(joinMessage) {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const socket = new WebSocket(`${protocol}//${window.location.host}/ws`);
    ws = socket;

    socket.onopen = () => {
        reconnectDelay = 1000;
        if (pingInterval) clearInterval(pingInterval);
        pingInterval = setInterval(() => send({ type: 'ping' }), 15000);
        if (token) sendReconnect();
        else if (joinMessage) send(joinMessage);
    };

    socket.onmessage = (event) => {
        let message;
        try { message = JSON.parse(event.data); } catch (e) { console.error('Parse error:', e); return; }
        handleMessage(message);
    };

    socket.onerror = () => { if (!token) showError('Chyba připojení'); };

    socket.onclose = (event) => {
        if (ws !== socket) return;
        if (pingInterval) { clearInterval(pingInterval); pingInterval = null; }
        ws = null;
        if (event.code === WS_CLOSE_ORIGIN_REJECTED || event.code === WS_CLOSE_TOO_MANY_CONNECTIONS) {
            showError(event.code === WS_CLOSE_TOO_MANY_CONNECTIONS ? 'Příliš mnoho připojení' : 'Připojení odmítnuto');
            return;
        }
        if (event.code === WS_CLOSE_REPLACED) {
            // Hráče převzalo jiné okno - nepřipojovat se zpět, jinak by se okna
            // navzájem donekonečna odpojovala
            showError('Hra je teď otevřená v jiném okně. Pro návrat sem obnov stránku.', 'info', 0);
            return;
        }
        if (token) {
            if (currentLobbyId) showError('Spojení přerušeno, připojuji znovu…', 'info');
            // Při výpadku serveru nebušit do něj každou sekundu donekonečna
            setTimeout(() => { if (token && !ws) connectWebSocket(); }, reconnectDelay);
            reconnectDelay = Math.min(reconnectDelay * 2, 30000);
        }
    };
}

function sendReconnect() {
    if (!token) return;
    const msg = { type: 'reconnect', token };
    if (resumeMode) msg.resume = true;
    send(msg);
}

// Úmyslné zavření - bez handlerů, ať se nehlásí "Chyba připojení"
// a nespouští automatické znovupřipojení
function closeSocket() {
    if (pingInterval) { clearInterval(pingInterval); pingInterval = null; }
    if (ws) {
        ws.onopen = ws.onmessage = ws.onerror = ws.onclose = null;
        try { ws.close(); } catch (e) { /* ignore */ }
        ws = null;
    }
}

async function offerSessionTakeover(name) {
    const takeOver = await showConfirm({
        title: 'Rozehraná hra',
        message: `Jako hráč „${name || '?'}“ jsi přihlášený v jiném okně nebo záložce.\nChceš hru převzít sem? Druhé okno se odpojí.`,
        okText: 'Převzít sem',
        cancelText: 'Nový hráč',
    });
    if (takeOver === null) return;
    resumeMode = false;
    if (takeOver) {
        sendReconnect();
    } else {
        // Session patří jinému oknu - nechat ji mu a přihlásit se jako nový hráč
        token = null;
        playerId = null;
        closeSocket();
        showScreen('login-screen');
    }
}

// =========================================================================
// Zprávy ze serveru
// =========================================================================
function handleMessage(m) {
    switch (m.type) {
        case 'pong':
            return;

        case 'join_ok':
            resumeMode = false;
            saveSession(m.player_id, m.token, m.name);
            playerName = m.name;
            storageSet(sessionStorage, 'is_super_power', m.is_super_power ? 'true' : '');
            if (pendingStart) {
                // Volba z úvodní stránky: rovnou založit místnost, bez mezikroku se seznamem
                awaitingRoom = true;
                send(pendingStart);
                pendingStart = null;
            } else {
                showScreen('lobby-browser-screen');
            }
            return;

        case 'reconnect_ok':
            resumeMode = false;
            playerName = m.name;
            saveSession(m.player_id, token, m.name);
            storageSet(sessionStorage, 'is_super_power', m.is_super_power ? 'true' : '');
            return;

        case 'lobby_list':
            updateLobbyBrowser(m.lobbies || []);
            if (pendingInvite) acceptInvite(m.lobbies || []);
            if (!currentLobbyId && !awaitingRoom) showScreen('lobby-browser-screen');
            return;

        case 'lobby_joined':
            if (currentLobbyId !== m.lobby_id) {
                clearMessages();
                const settings = document.getElementById('room-settings');
                if (settings) settings.open = false;  // v nové místnosti začínají pravidla sbalená
            }
            currentLobbyId = m.lobby_id;
            awaitingRoom = false;
            pendingInvite = null;
            storageRemove(sessionStorage, 'invite_room');
            isSpectator = !!m.spectator;
            setText('room-title', m.lobby_name);
            showScreen('lobby-screen');
            return;

        case 'lobby_left':
            leaveRoomLocally();
            return;

        case 'error':
            if (m.code === 'session_active') {
                offerSessionTakeover(m.player_name);
                return;
            }
            if (awaitingRoom) {
                // Místnost se nepodařilo založit (např. limit) - hráč je přihlášený, ukázat seznam
                awaitingRoom = false;
                showScreen('lobby-browser-screen');
            }
            showError(m.message || 'Nastala chyba');
            // Session se zahazuje jen při chybě tokenu (kód od serveru, ne text chyby)
            if (TOKEN_ERROR_CODES.includes(m.code)) {
                clearSession();
                closeSocket();
                showScreen('login-screen');
            }
            return;

        case 'lobby_state': {
            currentRoomState = m;
            syncReconnectDeadlines(m.players || []);
            updateLobby(m);
            const onGame = visibleScreen() === 'game-screen';
            if (m.status === 'waiting' || !onGame) {
                if (m.status === 'waiting') { currentGameState = null; stopGameTimers(); }
                if (m.status === 'waiting' || !currentGameState) showScreen('lobby-screen');
            }
            return;
        }

        case 'game_state': {
            const wasLobby = visibleScreen() === 'lobby-screen';
            currentGameState = m;
            isSpectator = !!m.you_are_spectator;
            syncReconnectDeadlines(m.players || []);
            showScreen('game-screen');
            updateGame(m);
            if (wasLobby && m.status === 'playing' && !gameLog.length) {
                logEvent('good', '🎲', 'Hra začíná!');
                playSound('game_start');
            }
            return;
        }

        case 'action_pending': {
            const a = m.action;
            const own = a.player_id === playerId;
            logEvent(own ? 'mine' : 'other', '🃏', { player: a.player_name }, ' hraje ', ...actionParts(a));
            if (!own) beep(520, 0.08);
            return;
        }

        case 'nope_played':
            logEvent(m.player_id === playerId ? 'mine' : 'warn', '🙅', { player: m.player_name }, ' hraje ',
                { card: 'NOPE' }, m.cancelled ? ' – akce je zrušená' : ' – akce zase platí');
            beep(330, 0.12);
            return;

        case 'action_resolved':
            describeResolution(m);
            return;

        case 'see_future':
            showSeeFutureModal(m.cards || []);
            return;

        case 'card_received':
            logEvent('private', '✅', 'Získáváš ', { card: m.card.type, title: m.card.title },
                m.reason === 'five' ? ' z odhazovacího balíčku' : [' od: ', { player: m.from_name }]);
            return;

        case 'card_lost':
            logEvent('private', '❌', 'Přicházíš o ', { card: m.card.type, title: m.card.title }, ' – bere ', { player: m.to_name });
            return;

        case 'choice_resolved':
            describeChoice(m);
            return;

        case 'kitten_placed': {
            const pos = m.position === 0 ? 'úplně navrch' : m.position >= m.pile_size - 1 ? 'úplně dospod' : `jako ${m.position + 1}. karta shora`;
            logEvent('private', '🤫', { card: 'EXPLODING_KITTEN' }, ` je zpátky v balíčku – ${pos}`);
            return;
        }

        case 'auto_draw':
            logEvent(m.player_id === playerId ? 'private' : 'warn', '⏱️', 'Čas vypršel – za hráče ',
                { player: m.player_name }, ' se lízalo automaticky');
            return;

        case 'card_drawn':
            logEvent('private', '🃏', 'Líznutá karta: ', { card: m.card.type, title: m.card.title });
            return;

        case 'player_drew':
            // Vlastní líznutí už ukazuje card_drawn (i s kartou)
            if (m.player_id !== playerId) logEvent('other', '🃏', { player: m.player_name }, ' si líznul(a) kartu');
            return;

        case 'player_died':
            if (m.player_id === playerId) logEvent('danger', '💥', 'Vybuchuješ – pro tebe hra končí');
            else logEvent('danger', '💥', { player: m.player_name }, ' vybuchuje a vypadává ze hry');
            playSound('exploding_kitten');
            if (m.player_id === playerId) showExplosionEffect();
            return;

        case 'exploding_kitten_defused':
            if (m.player_id === playerId) {
                logEvent('good', '🛡️', 'Zneškodňuješ ', { card: 'EXPLODING_KITTEN' }, ' – teď ho vrať do balíčku');
                playSound('defused');
            } else {
                logEvent('good', '🛡️', { player: m.player_name }, ' zneškodňuje ', { card: 'EXPLODING_KITTEN' });
            }
            return;

        case 'player_disconnected':
            logEvent('warn', '📡', { player: m.player_name }, ` – spojení přerušeno, čekáme ${m.grace_seconds} s`);
            return;

        case 'player_reconnected':
            logEvent('good', '🔌', { player: m.player_name }, ' je zpět ve hře');
            return;

        case 'player_left': {
            const reasons = {
                left: ['🚪', ' opouští hru'],
                timeout: ['⌛', ' – vypršel čas na návrat, vypadává ze hry'],
                disconnected: ['📴', ' – spojení se nepodařilo obnovit, vypadává ze hry'],
            };
            const [icon, text] = reasons[m.reason] || reasons.left;
            logEvent('warn', icon, { player: m.player_name }, text);
            return;
        }

        case 'game_end':
            if (!m.winner_name) logEvent('warn', '🏁', 'Hra skončila bez vítěze');
            else if (m.winner_id === playerId) logEvent('good', '🏆', 'Vítězství je tvoje!');
            else logEvent('good', '🏆', 'Vítězství: ', { player: m.winner_name });
            playSound('game_end');
            return;

        case 'leave_ok':
            clearSession();
            closeSocket();
            showScreen('login-screen');
            return;

        case 'you_were_removed':
            leaveRoomLocally();
            showError(m.message || 'Byli jste odebráni');
            return;

        case 'player_removed':
            logEvent('warn', '🚫', { player: m.player_name }, ' už není ve hře (odebrání správcem)');
            return;

        case 'deck_view':
            if (typeof window.showDeckModal === 'function') window.showDeckModal(m.cards || []);
            return;
    }
}

// Popis akce jako prostý text (ukazatel nahoře)
function describeAction(a) {
    const target = a.target_name ? ` → ${a.target_name}` : '';
    if (a.kind === 'card') return `${cardName(a.card_type)}${target}`;
    if (a.kind === 'pair') return `kombinaci 2× ${cardName(a.card_types[0])}${target}`;
    if (a.kind === 'triple') return `kombinaci 3× ${cardName(a.card_types[0])}${target} a chce kartu ${cardName(a.named_type)}`;
    if (a.kind === 'five') return 'kombinaci 5 různých karet';
    return 'kartu';
}

// Popis akce pro průběh hry (štítky karet a jména)
function actionParts(a) {
    const target = a.target_name ? [' → ', { player: a.target_name }] : [];
    if (a.kind === 'card') return [{ card: a.card_type }, ...target];
    if (a.kind === 'pair') return ['kombinaci 2× ', { card: a.card_types[0] }, ...target];
    if (a.kind === 'triple') return ['kombinaci 3× ', { card: a.card_types[0] }, ...target, ' a chce ', { card: a.named_type }];
    if (a.kind === 'five') return ['kombinaci 5 různých karet'];
    return ['kartu'];
}

function describeResolution(m) {
    const a = m.action;
    if (m.cancelled) {
        logEvent('danger', '🚫', ...actionParts(a), ' – zrušeno kartou ', { card: 'NOPE' });
    } else if (a.kind === 'card' && a.card_type === 'ATTACK' && m.next_player_name) {
        logEvent('warn', '⚔️', { player: m.next_player_name }, ` musí odehrát ${m.turns} ${czPlural(m.turns, 'tah', 'tahy', 'tahů')}`);
    } else if (a.kind === 'card' && a.card_type === 'REVERSE') {
        logEvent('other', '🔄', `Směr hry je teď ${m.reverse_direction ? 'dozadu' : 'dopředu'}`);
    } else if (a.kind === 'card' && a.card_type === 'SHUFFLE') {
        logEvent('other', '🔀', 'Balíček je zamíchaný');
    } else if (m.transfer && m.transfer.to_id !== playerId && m.transfer.from_id !== playerId) {
        logEvent('other', '🤲', { player: m.transfer.to_name }, ' bere kartu hráči ', { player: m.transfer.from_name });
    } else if (m.missed) {
        logEvent('other', '🤷', ...actionParts(a), ' – bez úspěchu');
    }
}

function describeChoice(m) {
    const auto = m.auto ? ' (čas vypršel, vybráno náhodně)' : '';
    const mine = m.player_id === playerId;
    if (m.kind === 'favor' && !mine) {
        logEvent('other', '🤲', { player: m.player_name }, ' dává kartu hráči ', { player: m.to_name }, auto);
    } else if (m.kind === 'defuse' && !mine) {
        logEvent('other', '🤫', { player: m.player_name }, ' tajně vrací ', { card: 'EXPLODING_KITTEN' }, ` do balíčku${auto}`);
    } else if (m.kind === 'five' && m.card) {
        logEvent(mine ? 'mine' : 'other', '♻️', { player: m.player_name }, ' bere z odhazovacího balíčku ',
            { card: m.card.type, title: m.card.title }, auto);
    }
    if (m.auto && mine) logEvent('private', '⏱️', 'Čas na výběr vypršel – vybráno náhodně');
}

// =========================================================================
// Obrazovky a pomocné funkce
// =========================================================================
function showScreen(screenId) {
    document.querySelectorAll('.screen').forEach(s => s.classList.add('hidden'));
    document.getElementById(screenId)?.classList.remove('hidden');
    document.body.dataset.screen = screenId;
}

function visibleScreen() {
    return document.querySelector('.screen:not(.hidden)')?.id;
}

function setText(id, text) {
    const el = document.getElementById(id);
    if (el) el.textContent = text;
}

function toggle(id, show) {
    document.getElementById(id)?.classList.toggle('hidden', !show);
}

function leaveRoomLocally() {
    currentLobbyId = null;
    currentRoomState = null;
    currentGameState = null;
    isSpectator = false;
    resetCombo();
    closeModal('choice-modal');
    openChoiceKey = null;
    stopGameTimers();
    showScreen('lobby-browser-screen');
}

function clearSession() {
    // Uloženou session prohlížeče mažeme jen pokud patří tomuto oknu
    if (token && storageGet(localStorage, 'token') === token) {
        storageRemove(localStorage, 'token');
        storageRemove(localStorage, 'player_id');
    }
    ['token', 'player_id', 'is_super_power'].forEach(k => storageRemove(sessionStorage, k));
    token = null;
    playerId = null;
    resumeMode = false;
    pendingStart = null;
    awaitingRoom = false;
    currentLobbyId = null;
    currentRoomState = null;
    currentGameState = null;
    closeAllModals();
    stopGameTimers();
}

let toastTimeout = null;

// Na přihlašovací obrazovce se chyba ukáže pod formulářem, jinde jako toast.
// duration 0 = hláška zůstane, dokud ji nenahradí jiná.
function showError(message, kind = 'error', duration = 4000) {
    const onLogin = visibleScreen() === 'login-screen';
    const target = onLogin ? document.getElementById('login-error') : getToast();
    if (!target) return;
    target.textContent = message;
    target.classList.toggle('info', kind === 'info');
    target.classList.add('show');
    clearTimeout(toastTimeout);
    if (duration > 0) toastTimeout = setTimeout(() => target.classList.remove('show'), duration);
}

function getToast() {
    let toast = document.getElementById('toast');
    if (!toast) {
        toast = document.createElement('div');
        toast.id = 'toast';
        toast.className = 'toast';
        toast.setAttribute('role', 'alert');
        document.body.appendChild(toast);
    }
    return toast;
}

function cardName(type) {
    return CARD_NAMES[type] || type || '';
}

// Čeština: 1 tah, 2–4 tahy, 0 a 5+ tahů
function czPlural(n, one, few, many) {
    if (n === 1) return one;
    if (n >= 2 && n <= 4) return few;
    return many;
}

function escapeHtml(text) {
    const d = document.createElement('div');
    d.textContent = text == null ? '' : String(text);
    return d.innerHTML;
}

// =========================================================================
// Modální okna: fokus uvnitř okna, Esc zavře, pozadí je neaktivní (inert)
// =========================================================================
const modalStack = [];

function modalEl(idOrEl) {
    return typeof idOrEl === 'string' ? document.getElementById(idOrEl) : idOrEl;
}

function openModal(idOrEl, { onCancel = null, focus = null } = {}) {
    const modal = modalEl(idOrEl);
    if (!modal) return;
    modal._onCancel = onCancel;
    if (!modalStack.includes(modal)) {
        modal._returnFocus = document.activeElement;
        modalStack.push(modal);
    }
    modal.classList.add('show');
    updateModalInert();
    const target = focus || modal.querySelector('button:not([disabled]), [tabindex="0"], input, select');
    if (target) setTimeout(() => target.focus(), 0);
}

function closeModal(idOrEl) {
    const modal = modalEl(idOrEl);
    if (!modal) return;
    modal.classList.remove('show');
    const idx = modalStack.indexOf(modal);
    if (idx === -1) return;
    modalStack.splice(idx, 1);
    updateModalInert();
    const back = modal._returnFocus;
    modal._returnFocus = null;
    if (back && typeof back.focus === 'function' && document.contains(back)) back.focus();
}

function cancelModal(modal) {
    if (modal?._onCancel) modal._onCancel();
    else closeModal(modal);
}

function closeAllModals() {
    [...modalStack].reverse().forEach(m => cancelModal(m));
}

function updateModalInert() {
    const container = document.querySelector('.container');
    if (container) container.inert = modalStack.length > 0;
    document.querySelectorAll('.modal').forEach(m => {
        // Aktivní je jen nejvrchnější okno
        m.inert = modalStack.length > 0 && m !== modalStack[modalStack.length - 1];
    });
}

function initModals() {
    document.querySelectorAll('.modal').forEach(modal => {
        modal.addEventListener('click', (e) => { if (e.target === modal) cancelModal(modal); });
    });
    document.addEventListener('keydown', (e) => {
        const top = modalStack[modalStack.length - 1];
        if (!top) return;
        if (e.key === 'Escape') {
            e.preventDefault();
            cancelModal(top);
        } else if (e.key === 'Tab') {
            const focusable = [...top.querySelectorAll('button:not([disabled]), [href], input, select, [tabindex="0"]')]
                .filter(el => el.offsetParent !== null);
            if (!focusable.length) return;
            const first = focusable[0];
            const last = focusable[focusable.length - 1];
            if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
            else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
            else if (!top.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
        }
    });
}

// Potvrzovací dialog místo nativního confirm(). Vrací Promise<boolean>,
// případně null, pokud dialog nahradil novější dotaz (volající pak nic nedělá).
function showConfirm({ title = 'Potvrzení', message = '', okText = 'Ano', cancelText = 'Zrušit', danger = false } = {}) {
    return new Promise(resolve => {
        const modal = document.getElementById('confirm-modal');
        const okBtn = document.getElementById('confirm-ok-btn');
        const cancelBtn = document.getElementById('confirm-cancel-btn');
        if (!modal || !okBtn || !cancelBtn) { resolve(false); return; }
        if (modal._resolve) modal._resolve(null);

        setText('confirm-title', title);
        setText('confirm-message', message);
        okBtn.textContent = okText;
        cancelBtn.textContent = cancelText;
        okBtn.className = danger ? 'btn-danger' : 'btn-primary';

        const finish = (result) => {
            if (modal._resolve !== finish) return;
            modal._resolve = null;
            okBtn.onclick = null;
            cancelBtn.onclick = null;
            closeModal(modal);
            resolve(result);
        };
        modal._resolve = finish;
        okBtn.onclick = () => finish(true);
        cancelBtn.onclick = () => finish(false);
        openModal(modal, { onCancel: () => finish(false), focus: danger ? cancelBtn : okBtn });
    });
}


// =========================================================================
// Úvodní stránka: jméno a tři způsoby hry
// =========================================================================
// kind: 'bots' (hra proti botům), 'friends' (nová místnost), 'join' (seznam místností / pozvánka)
function startFromHome(kind) {
    const nameBox = document.getElementById('login-name');
    const input = document.getElementById('player-name');
    const name = input?.value.trim();
    if (!name) {
        nameBox?.classList.add('needs-name');
        input?.focus();
        showError('Nejdřív napiš, jak se jmenuješ');
        return;
    }
    nameBox?.classList.remove('needs-name');
    storageSet(localStorage, 'player_name', name);
    const msg = { type: 'join', name };
    const pwd = document.getElementById('player-password')?.value.trim();
    if (isAdminPage && pwd) msg.password = pwd;
    // Nové přihlášení - stará session (např. po restartu serveru) se zahodí
    clearSession();
    closeSocket();
    if (kind === 'bots') pendingStart = { type: 'create_lobby', bots: getBotCount() };
    else if (kind === 'friends') pendingStart = { type: 'create_lobby' };
    if (kind !== 'join' && pendingInvite) {
        // Hráč si vybral jinou hru než tu z pozvánky
        pendingInvite = null;
        storageRemove(sessionStorage, 'invite_room');
        renderInviteCard();
    }
    connectWebSocket(msg);
}

// Zpět na úvod: odhlášení opustí i místnost (server odpoví leave_ok)
function goHome() {
    if (ws?.readyState === WebSocket.OPEN) send({ type: 'logout' });
    else { clearSession(); closeSocket(); showScreen('login-screen'); }
}

function getBotCount() {
    const n = Number(document.querySelector('.bot-count [aria-checked="true"]')?.dataset.bots);
    return Number.isInteger(n) && n >= 1 && n <= 4 ? n : 2;
}

// Počet soupeřů: segmentová volba (radiogroup), poslední volba se pamatuje v prohlížeči
function initBotCount() {
    const buttons = [...document.querySelectorAll('.bot-count [data-bots]')];
    if (!buttons.length) return;
    const select = (btn, save) => {
        buttons.forEach(b => {
            const on = b === btn;
            b.setAttribute('aria-checked', on ? 'true' : 'false');
            b.tabIndex = on ? 0 : -1;
        });
        if (save) storageSet(localStorage, 'bot_count', btn.dataset.bots);
    };
    const saved = storageGet(localStorage, 'bot_count');
    select(buttons.find(b => b.dataset.bots === saved)
        || buttons.find(b => b.getAttribute('aria-checked') === 'true') || buttons[0], false);
    buttons.forEach((btn, i) => {
        btn.addEventListener('click', () => select(btn, true));
        btn.addEventListener('keydown', (e) => {
            const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
            if (!step) return;
            e.preventDefault();
            const next = buttons[(i + step + buttons.length) % buttons.length];
            select(next, true);
            next.focus();
        });
    });
}

// Pozvánka v adrese (/?room=…): karta Připojit se vystoupí a vede rovnou do místnosti
function renderInviteCard() {
    const invited = !!pendingInvite;
    document.getElementById('mode-join')?.classList.toggle('highlight', invited);
    setText('mode-join-text', invited
        ? 'Máš pozvánku do místnosti. Napiš jméno a připoj se.'
        : 'Vyber si místnost ze seznamu, nebo se dívej na rozehranou hru.');
    setText('join-btn', invited ? 'Připojit se' : 'Zobrazit místnosti');
}

// Přejmenování místnosti přímo u nadpisu
function openRenameForm() {
    if (!document.getElementById('room-title-row')?.classList.contains('editable')) return;
    const input = document.getElementById('room-name-edit');
    if (input) input.value = currentRoomState?.lobby_name || document.getElementById('room-title')?.textContent || '';
    toggle('room-title-row', false);
    toggle('rename-room-form', true);
    input?.focus();
    input?.select();
}

function closeRenameForm() {
    toggle('rename-room-form', false);
    toggle('room-title-row', true);
}

function submitRename() {
    const name = document.getElementById('room-name-edit')?.value.trim();
    closeRenameForm();
    if (name && name !== currentRoomState?.lobby_name) send({ type: 'rename_lobby', name });
}

// =========================================================================
// Seznam místností
// =========================================================================
function updateLobbyBrowser(lobbies) {
    const list = document.getElementById('lobbies-list');
    if (!list) return;
    list.innerHTML = '';
    if (lobbies.length === 0) {
        list.innerHTML = '<div class="no-lobbies">Zatím tu není žádná místnost.<br>Novou hru založíš na úvodu.</div>';
        return;
    }
    const statusMap = { waiting: 'Čeká na hráče', playing: 'Probíhá hra', finished: 'Hra skončila' };
    const isSuperPower = storageGet(sessionStorage, 'is_super_power') === 'true';
    lobbies.forEach(lobby => {
        const waiting = lobby.status === 'waiting';
        const full = lobby.player_count >= lobby.max_players;
        const canJoin = waiting && !full;
        const viewers = lobby.spectator_count ? ` &bull; 👀 ${lobby.spectator_count}` : '';
        const div = document.createElement('div');
        div.className = 'lobby-item';
        div.innerHTML = `
            <div class="lobby-info">
                <div class="lobby-name-text">${escapeHtml(lobby.name)}</div>
                <div class="lobby-details">${lobby.player_count}/${lobby.max_players} hráčů &bull; ${statusMap[lobby.status] || ''}${viewers}</div>
            </div>
            <div class="lobby-actions">
                ${isSuperPower ? '<button class="btn-delete-lobby" title="Smazat místnost" aria-label="Smazat místnost">✕</button>' : ''}
                <button class="btn-primary lobby-join-btn">${canJoin ? 'Připojit' : 'Sledovat'}</button>
            </div>`;
        div.querySelector('.lobby-join-btn').addEventListener('click', () => {
            send({ type: 'join_lobby', lobby_id: lobby.lobby_id, spectate: !canJoin });
        });
        div.querySelector('.btn-delete-lobby')?.addEventListener('click', async (e) => {
            e.stopPropagation();
            const ok = await showConfirm({
                title: 'Smazat místnost?', message: `Místnost „${lobby.name}“ zmizí a hráči v ní skončí.`,
                okText: 'Smazat', cancelText: 'Nechat', danger: true,
            });
            if (ok) send({ type: 'delete_lobby', lobby_id: lobby.lobby_id });
        });
        list.appendChild(div);
    });
}

function acceptInvite(lobbies) {
    const room = pendingInvite;
    pendingInvite = null;
    storageRemove(sessionStorage, 'invite_room');
    renderInviteCard();
    if (currentLobbyId) return;
    const lobby = lobbies.find(l => l.lobby_id === room);
    if (!lobby) { showError('Místnost z pozvánky už neexistuje'); return; }
    const canJoin = lobby.status === 'waiting' && lobby.player_count < lobby.max_players;
    send({ type: 'join_lobby', lobby_id: room, spectate: !canJoin });
}

// =========================================================================
// Místnost (před hrou)
// =========================================================================
let isReady = false;

const ATTACK_RULES = {
    plus1: { chip: 'Útok +1 tah', desc: 'Další hráč odehraje o jeden tah víc, než měl útočník.' },
    official: { chip: 'Útok 2 tahy, sčítá se', desc: 'Další hráč odehraje 2 tahy. Útok na útok se sčítá: zbylé tahy + 2.' },
    classic: { chip: 'Útok vždy 2 tahy', desc: 'Další hráč odehraje vždy 2 tahy, útoky se nesčítají.' },
};

function turnTimeLabel(seconds) {
    if (!seconds) return 'Bez limitu';
    if (seconds < 60) return `${seconds} s`;
    return `${String(seconds / 60).replace('.', ',')} min`;
}

// Pravidla místnosti - shrnutí do štítků, popis zvolené varianty, stav ovládacích prvků.
// Mění je jen zakladatel, dokud se nehraje.
function renderRoomSettings(room) {
    const s = room.settings || {};
    const canEdit = room.owner_id === playerId && room.status === 'waiting';
    const attack = ATTACK_RULES[s.attack_mode] || ATTACK_RULES.plus1;
    const seconds = Number(s.turn_seconds) || 0;

    const chips = [
        ['⚔️', attack.chip],
        ['⏱️', seconds ? `${turnTimeLabel(seconds)} na tah` : 'Bez časového limitu'],
    ];
    if (s.cat_cards) chips.push(['🐱', 'Kočičí karty']);
    if (s.include_reverse) chips.push(['🔄', 'Změna směru']);
    if (s.hard_mode) chips.push(['💣', 'Těžší hra']);
    const summary = document.getElementById('settings-summary');
    if (summary) {
        summary.replaceChildren(...chips.map(([icon, text]) => {
            const chip = document.createElement('span');
            chip.className = 'rs-chip';
            chip.textContent = `${icon} ${text}`;
            return chip;
        }));
    }

    setText('rule-attack-desc', attack.desc);
    setText('rule-time-desc', seconds
        ? `Na tah má hráč ${turnTimeLabel(seconds)}, pak se za něj lízne automaticky.`
        : 'Hráči mají na tah neomezeně času.');

    document.querySelectorAll('[data-setting]').forEach(input => {
        const value = s[input.dataset.setting];
        if (input.type === 'checkbox') input.checked = !!value;
        else if (input.type === 'radio') input.checked = input.value === String(value);
        else input.value = String(value);
        input.disabled = !canEdit;
    });
    document.getElementById('room-settings')?.classList.toggle('readonly', !canEdit);
    setText('rs-toggle-closed', canEdit ? 'Upravit' : 'Zobrazit');
    let note = 'Změna pravidel zruší připravenost všech hráčů.';
    if (!canEdit) note = room.status === 'waiting' ? 'Pravidla nastavuje zakladatel místnosti 👑.' : 'Během hry pravidla měnit nejde.';
    setText('settings-note', note);
}

function updateLobby(room) {
    // Název místnosti: zakladatel ho může přepsat, dokud se nehraje
    setText('room-title', room.lobby_name);
    const canRename = room.owner_id === playerId && room.status === 'waiting';
    document.getElementById('room-title-row')?.classList.toggle('editable', canRename);
    toggle('rename-room-btn', canRename);
    if (!canRename) closeRenameForm();

    // Boty přidává a odebírá zakladatel, dokud se nehraje
    const canManageBots = room.owner_id === playerId && room.status === 'waiting';
    const list = document.getElementById('players-list');
    if (list) {
        list.innerHTML = '';
        room.players.forEach(player => {
            const div = document.createElement('div');
            div.className = `player-item ${player.ready ? 'ready' : ''}`;
            div.dataset.playerId = player.player_id;
            const owner = player.player_id === room.owner_id ? ' <span title="Zakladatel místnosti">👑</span>' : '';
            const me = player.player_id === playerId ? ' <span class="me-tag">(ty)</span>' : '';
            const bot = player.is_bot ? ' <span class="bot-tag" title="Hraje za něj počítač">🤖 bot</span>' : '';
            let status = player.ready ? '✓ Připraven' : 'Čeká…';
            if (room.status !== 'waiting') status = player.alive !== false ? 'Ve hře' : 'Vypadl';
            if (player.connected === false) status = `📴 Odpojen(a)${reconnectBadge(player.player_id)}`;
            const removeBot = player.is_bot && canManageBots
                ? `<button type="button" class="remove-bot-btn" data-remove-bot="${escapeHtml(player.player_id)}"
                       title="Odebrat bota" aria-label="Odebrat bota ${escapeHtml(player.name)}">✕</button>`
                : '';
            div.innerHTML = `<div class="player-item-left"><span class="player-name">${escapeHtml(player.name)}</span>${owner}${me}${bot}</div>
                <span class="ready-status">${status}</span>${removeBot}`;
            list.appendChild(div);
        });
    }
    toggle('add-bot-btn', canManageBots && room.players.length < (room.max_players || 5));

    const spectators = room.spectators || [];
    setText('spectators-line', spectators.length ? `👀 Diváci: ${spectators.map(s => s.name).join(', ')}` : '');
    toggle('spectators-line', spectators.length > 0);

    renderRoomSettings(room);

    const me = room.players.find(p => p.player_id === playerId);
    const readyBtn = document.getElementById('ready-btn');
    if (readyBtn) {
        readyBtn.classList.toggle('hidden', room.status !== 'waiting' || !me);
        isReady = !!me?.ready;
        readyBtn.textContent = isReady ? 'Zrušit připravenost' : 'Připraven';
    }

    const status = document.getElementById('lobby-status');
    if (status) {
        status.className = 'status-message';
        if (!me) {
            status.textContent = '👀 Jsi v místnosti jako divák.';
        } else if (room.status !== 'waiting') {
            status.textContent = room.status === 'playing' ? 'Probíhá hra' : 'Hra skončila';
        } else if (room.can_start) {
            status.textContent = 'Všichni jsou připraveni! Hra začíná…';
            status.classList.add('ok');
        } else if (room.players.length < 2) {
            status.textContent = canManageBots
                ? 'Čekáme na další hráče – pošli jim pozvánku 🔗, nebo přidej bota 🤖'
                : 'Čekáme na další hráče – pošli jim pozvánku 🔗';
        } else {
            status.textContent = `Čekáme, až budou všichni připraveni (${room.players.filter(p => p.ready).length}/${room.players.length})`;
        }
    }
    window.onRoomRendered?.(room);
}

// =========================================================================
// Hra
// =========================================================================
function updateGame(state) {
    const me = state.players.find(p => p.player_id === playerId);
    const playing = state.status === 'playing';
    const myTurn = playing && !isSpectator && me?.alive && state.current_player_id === playerId;
    const busy = !!(state.pending_action || state.pending_choice);

    // Tlačítka
    const finished = state.status === 'finished';
    toggle('restart-game-btn', finished);
    toggle('leave-room-btn', finished || isSpectator || (me && !me.alive));
    toggle('draw-card-btn', playing && !isSpectator && me?.alive);
    toggle('leave-game-btn', playing && !isSpectator && me?.alive);
    toggle('combo-btn', playing && !isSpectator && me?.alive);
    const drawBtn = document.getElementById('draw-card-btn');
    if (drawBtn) drawBtn.disabled = !myTurn || busy;
    const comboBtn = document.getElementById('combo-btn');
    if (comboBtn) comboBtn.disabled = !myTurn || busy;
    if (!myTurn || busy) resetCombo();
    toggle('spectator-note', isSpectator);
    setText('hand-title', isSpectator ? 'Sledování hry' : 'Tvoje karty');

    renderTable(state);
    renderPlayers(state);
    renderBanners(state, me, myTurn);
    renderHand(me?.hand || [], state, myTurn, busy);
    renderChoice(state);
    if (!playing) closeModal('target-modal');
    notifyTurn(state, myTurn);
    startTimers(state);
    window.onGameRendered?.(state, me);
}

function renderTable(state) {
    setText('deck-size', `${state.draw_pile_size} ${czPlural(state.draw_pile_size, 'karta', 'karty', 'karet')}`);
    const kittens = state.kittens_in_deck || 0;
    const chance = state.draw_pile_size ? Math.round(kittens / state.draw_pile_size * 100) : 0;
    setText('kittens-info', `💣 ${kittens} ${czPlural(kittens, 'koťátko', 'koťátka', 'koťátek')} · šance ${chance} %`);
    setText('direction-indicator', `Směr: ${state.reverse_direction ? '⬅️ dozadu' : '➡️ dopředu'}`);

    const top = document.getElementById('discard-top');
    if (top) {
        top.innerHTML = '';
        top.classList.toggle('empty', !state.discard_top);
        if (state.discard_top) top.appendChild(buildCard(state.discard_top, { mini: true }));
        else top.textContent = '–';
    }
    setText('discard-size', state.discard_pile_size ? `${state.discard_pile_size} ${czPlural(state.discard_pile_size, 'karta', 'karty', 'karet')}` : '');
}

function renderPlayers(state) {
    const container = document.getElementById('players-container');
    if (!container) return;
    container.innerHTML = '';
    const chooser = state.pending_choice?.chooser_id;
    state.players.forEach(player => {
        const div = document.createElement('div');
        const current = player.player_id === state.current_player_id && state.status === 'playing';
        div.className = `player-card ${current ? 'current' : ''} ${!player.alive ? 'dead' : ''} ${player.player_id === playerId ? 'me' : ''}`;
        const turns = state.pending_turns?.[player.player_id] || 0;
        const turnsText = current && turns > 1 ? `<div class="player-turns">${turns} ${czPlural(turns, 'tah', 'tahy', 'tahů')}</div>` : '';
        const owner = player.player_id === state.owner_id ? ' 👑' : '';
        let status = '';
        if (!player.alive) status = '<div class="player-status dead">💀 Vybuchl(a)</div>';
        else if (player.connected === false) status = `<div class="player-status disconnected">📴 Odpojen(a)${reconnectBadge(player.player_id)}</div>`;
        else if (player.player_id === chooser) status = '<div class="player-status choosing">🤔 Vybírá…</div>';
        else if (player.player_id === state.winner_id) status = '<div class="player-status winner">🏆 Vítězství</div>';
        div.innerHTML = `
            <div class="player-name">${escapeHtml(player.name)}${owner}${player.is_bot ? ' <span class="bot-tag" title="Bot">🤖</span>' : ''}${player.player_id === playerId ? ' <span class="me-tag">(ty)</span>' : ''}</div>
            ${turnsText}
            <div class="hand-size">🃏 ${player.hand_size}</div>
            ${status}`;
        container.appendChild(div);
    });
    if (state.spectators?.length) {
        const div = document.createElement('div');
        div.className = 'spectators-chip';
        div.textContent = `👀 ${state.spectators.length}`;
        div.title = `Diváci: ${state.spectators.map(s => s.name).join(', ')}`;
        container.appendChild(div);
    }
}

function renderBanners(state, me, myTurn) {
    const banner = document.getElementById('turn-banner');
    if (!banner) return;
    const current = state.players.find(p => p.player_id === state.current_player_id);
    let text = '';
    let cls = 'turn-banner';
    if (state.status === 'finished') {
        const winner = state.players.find(p => p.player_id === state.winner_id);
        text = winner ? `🎉 Vítězství: ${winner.name}!` : '🏁 Hra skončila';
        cls += ' finished';
    } else if (myTurn) {
        const turns = state.pending_turns?.[playerId] || 1;
        text = turns > 1 ? `🎯 Jsi na tahu! Zbývají ti ${turns} ${czPlural(turns, 'tah', 'tahy', 'tahů')}.` : '🎯 Jsi na tahu!';
        cls += ' mine';
    } else if (me && !me.alive) {
        text = `💀 Vypadl(a) jsi – hru sleduješ dál. Na tahu: ${current?.name || '?'}`;
    } else if (current) {
        text = `${isSpectator ? '👀 ' : ''}Na tahu: ${current.name}`;
    }

    // Zahraná akce (okno pro Nené) nebo volba hráče: text i odpočet jsou přímo v liště,
    // takže se při každé zahrané kartě nic neposouvá
    const playing = state.status === 'playing';
    const pa = playing ? state.pending_action : null;
    const pc = playing ? state.pending_choice : null;
    let canNope = false;
    if (pa) {
        canNope = !isSpectator && !!me?.alive && (me.hand || []).some(c => c.type === 'NOPE');
        text = `⚡ ${pa.player_id === playerId ? 'Hraješ' : `${pa.player_name} hraje`} ${describeAction(pa)}`;
        if (pa.nopes) text += pa.cancelled ? ' – zrušeno Nené' : ' – Nené přebito dalším Nené';
        if (canNope) text += pa.nopes ? ' · odpověz Nené!' : ' · Nené?';
        cls = 'turn-banner pending';
    } else if (pc) {
        const texts = {
            favor: `${pc.chooser_name} vybírá kartu pro hráče ${pc.beneficiary_name}`,
            defuse: `${pc.chooser_name} tajně vrací Výbušné koťátko do balíčku`,
            five: `${pc.chooser_name} vybírá kartu z odhazovacího balíčku`,
        };
        text = `🤔 ${texts[pc.kind] || 'Čeká se na volbu hráče'}`;
        cls = 'turn-banner pending';
    }
    setText('turn-text', text);
    banner.title = text;
    banner.className = cls;
    banner.classList.toggle('can-nope', canNope);
    banner.classList.toggle('cancelled', !!pa?.cancelled);
    banner.classList.toggle('hidden', !text);
    toggle('pending-progress', !!(pa || pc));
}

// Upozornění, že jsem na tahu: pípnutí, vibrace a blikající titulek na pozadí
function notifyTurn(state, myTurn) {
    const owner = state.status === 'playing' ? state.current_player_id : null;
    if (myTurn && lastTurnOwner !== playerId) {
        beep(880, 0.12);
        setTimeout(() => beep(1175, 0.15), 150);
        try { navigator.vibrate?.([120, 60, 120]); } catch (e) { /* ignore */ }
        if (document.hidden) startTitleBlink();
    }
    lastTurnOwner = owner;
}

function startTitleBlink() {
    stopTitleBlink();
    let on = false;
    titleBlink = setInterval(() => {
        on = !on;
        document.title = on ? '🎯 Jsi na tahu!' : baseTitle;
    }, 1000);
}

function stopTitleBlink() {
    if (titleBlink) clearInterval(titleBlink);
    titleBlink = null;
    document.title = baseTitle;
}

document.addEventListener('visibilitychange', () => { if (!document.hidden) stopTitleBlink(); });

// =========================================================================
// Karty
// =========================================================================
function buildCard(card, { mini = false } = {}) {
    const el = document.createElement('div');
    el.className = `card card-type-${card.type.toLowerCase()} ${mini ? 'mini' : ''}`;
    if (card.asset_path) {
        el.style.backgroundImage = `url(${card.asset_path})`;
        el.classList.add('has-image');
    } else {
        el.classList.add('no-image');
    }
    el.innerHTML = `
        ${card.asset_path ? '' : `<div class="card-icon" aria-hidden="true">${escapeHtml(card.icon || '🐱')}</div>`}
        <div class="card-title">${escapeHtml(card.title)}</div>`;
    el.title = mini ? card.title : `${card.title} – ${card.description}`;
    return el;
}

function renderHand(hand, state, myTurn, busy) {
    const handDiv = document.getElementById('my-hand');
    if (!handDiv) return;
    const playing = state.status === 'playing';
    const me = state.players.find(p => p.player_id === playerId);
    const nopeWindow = playing && !!state.pending_action && me?.alive;

    const sorted = [...hand].sort((a, b) => {
        const diff = CARD_ORDER.indexOf(a.type) - CARD_ORDER.indexOf(b.type);
        return diff !== 0 ? diff : a.id.localeCompare(b.id);
    });
    // Vybrané karty kombinace, které už v ruce nejsou, zahodit
    [...comboSelection].forEach(id => { if (!hand.some(c => c.id === id)) comboSelection.delete(id); });

    handDiv.innerHTML = '';
    sorted.forEach(card => {
        const el = buildCard(card);
        let active = false;
        if (comboMode) active = card.type !== 'EXPLODING_KITTEN';
        else if (nopeWindow) active = card.type === 'NOPE';
        else if (myTurn && !busy) active = SOLO_CARDS.includes(card.type);
        el.classList.toggle('disabled', !active);
        el.classList.toggle('nope-ready', nopeWindow && card.type === 'NOPE');
        el.classList.toggle('selected', comboSelection.has(card.id));
        el.setAttribute('role', 'listitem');
        el.tabIndex = 0;
        el.setAttribute('aria-disabled', active ? 'false' : 'true');
        if (comboMode) el.setAttribute('aria-pressed', comboSelection.has(card.id) ? 'true' : 'false');
        el.setAttribute('aria-label', `${card.title}. ${card.description}${active ? '' : ' (teď nelze zahrát)'}`);

        // Popis karty je jen v bublině (title) a v aria-label
        el.addEventListener('click', () => { if (active) onCardActivated(card); });
        el.addEventListener('keydown', (e) => {
            if ((e.key === 'Enter' || e.key === ' ') && active) {
                e.preventDefault();
                onCardActivated(card);
            }
        });
        handDiv.appendChild(el);
    });
    updateComboButton();
}

function onCardActivated(card) {
    if (comboMode) {
        if (comboSelection.has(card.id)) comboSelection.delete(card.id);
        else if (comboSelection.size < 5) comboSelection.add(card.id);
        if (currentGameState) updateGame(currentGameState);
        return;
    }
    if (card.type === 'NOPE') { send({ type: 'play_card', card_id: card.id }); return; }
    if (card.type === 'FAVOR') {
        askTarget({ title: 'Tohle si vezmu – od koho?', onPick: (target) => send({ type: 'play_card', card_id: card.id, target_player_id: target }) });
        return;
    }
    send({ type: 'play_card', card_id: card.id });
}

// =========================================================================
// Kombinace
// =========================================================================
function resetCombo() {
    comboMode = false;
    comboSelection.clear();
    const btn = document.getElementById('combo-btn');
    if (btn) { btn.setAttribute('aria-pressed', 'false'); btn.classList.remove('active'); btn.textContent = '🃏 Kombinace'; }
    toggle('play-combo-btn', false);
}

function updateComboButton() {
    const play = document.getElementById('play-combo-btn');
    if (!play) return;
    play.classList.toggle('hidden', !comboMode);
    play.textContent = `Zahrát kombinaci (${comboSelection.size})`;
    play.disabled = ![2, 3, 5].includes(comboSelection.size);
}

function playCombo() {
    const hand = currentGameState?.players.find(p => p.player_id === playerId)?.hand || [];
    const cards = hand.filter(c => comboSelection.has(c.id));
    const ids = cards.map(c => c.id);
    const types = new Set(cards.map(c => c.type));
    if ((cards.length === 2 || cards.length === 3) && types.size === 1) {
        askTarget({
            title: cards.length === 2 ? 'Kombinace 2 karet – komu vezmeš náhodnou kartu?' : 'Kombinace 3 karet – po kom chceš kartu?',
            named: cards.length === 3,
            onPick: (target, named) => {
                send({ type: 'play_combo', card_ids: ids, target_player_id: target, named_type: named });
                resetCombo();
            },
        });
    } else if (cards.length === 5 && types.size === 5) {
        send({ type: 'play_combo', card_ids: ids });
        resetCombo();
    } else {
        showError('Kombinace je 2 nebo 3 stejné karty, nebo 5 různých');
    }
}

// =========================================================================
// Výběr cíle
// =========================================================================
function askTarget({ title, named = false, onPick }) {
    if (!currentGameState) return;
    targetRequest = { onPick };
    setText('target-title', title);
    const row = document.getElementById('named-type-row');
    const select = document.getElementById('named-type-select');
    row?.classList.toggle('hidden', !named);
    if (named && select) {
        select.innerHTML = CARD_ORDER.map(t => `<option value="${t}">${escapeHtml(cardName(t))}</option>`).join('');
    }
    const list = document.getElementById('target-players-list');
    list.innerHTML = '';
    currentGameState.players.filter(p => p.player_id !== playerId && p.alive).forEach(p => {
        const empty = !p.hand_size;
        const item = document.createElement('button');
        item.type = 'button';
        item.className = `favor-player-item ${empty ? 'disabled' : ''}`;
        item.disabled = empty;
        item.innerHTML = `<span class="favor-player-name">${escapeHtml(p.name)}</span>
            <span class="favor-player-hand">${p.hand_size} ${czPlural(p.hand_size, 'karta', 'karty', 'karet')}</span>`;
        item.addEventListener('click', () => {
            const req = targetRequest;
            targetRequest = null;
            closeModal('target-modal');
            req?.onPick(p.player_id, named ? select.value : undefined);
        });
        list.appendChild(item);
    });
    if (!list.children.length) list.innerHTML = '<p>Žádný dostupný cíl</p>';
    openModal('target-modal', { onCancel: () => { targetRequest = null; closeModal('target-modal'); } });
}

// =========================================================================
// Volby (dát kartu, vrátit koťátko, vzít z odhazovacího balíčku)
// =========================================================================
function renderChoice(state) {
    const pc = state.pending_choice;
    const mine = pc && pc.chooser_id === playerId && state.status === 'playing';
    if (!mine) {
        if (openChoiceKey) closeModal('choice-modal');
        openChoiceKey = null;
        return;
    }
    const key = `${pc.kind}:${pc.chooser_id}:${state.discard_pile_size}:${state.draw_pile_size}`;
    if (openChoiceKey === key) return;
    openChoiceKey = key;
    const body = document.getElementById('choice-body');
    body.innerHTML = '';

    if (pc.kind === 'favor') {
        setText('choice-title', `${pc.beneficiary_name} chce kartu`);
        setText('choice-hint', 'Vyber, kterou kartu mu dáš.');
        const hand = state.players.find(p => p.player_id === playerId)?.hand || [];
        body.appendChild(cardPicker(hand, card => send({ type: 'choose', card_id: card.id })));
    } else if (pc.kind === 'five') {
        setText('choice-title', 'Vezmi si kartu z odhazovacího balíčku');
        setText('choice-hint', 'Kombinace 5 různých karet ti dovolí vzít libovolnou odhozenou kartu.');
        body.appendChild(cardPicker(pc.options?.cards || [], card => send({ type: 'choose', card_id: card.id })));
    } else if (pc.kind === 'defuse') {
        const max = pc.options?.max_position ?? state.draw_pile_size;
        setText('choice-title', 'Kam vrátíš Výbušné koťátko?');
        setText('choice-hint', 'Nikdo kromě tebe neuvidí, kam ho dáš.');
        body.appendChild(defusePicker(max));
    }
    openModal('choice-modal', { onCancel: () => {} });
}

function cardPicker(cards, onPick) {
    const wrap = document.createElement('div');
    wrap.className = 'modal-cards choice-cards';
    cards.forEach(card => {
        const el = buildCard(card);
        el.tabIndex = 0;
        el.setAttribute('role', 'button');
        el.classList.add('pickable');
        const pick = () => { onPick(card); closeModal('choice-modal'); };
        el.addEventListener('click', pick);
        el.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); } });
        wrap.appendChild(el);
    });
    if (!cards.length) wrap.innerHTML = '<p>Není z čeho vybírat.</p>';
    return wrap;
}

function defusePicker(max) {
    const wrap = document.createElement('div');
    wrap.className = 'defuse-picker';
    const label = (pos) => pos === 0 ? 'úplně navrch (lízne se jako další)' : pos >= max ? 'úplně dospod' : `${pos + 1}. karta shora`;
    wrap.innerHTML = `
        <input type="range" id="defuse-range" min="0" max="${max}" value="${Math.floor(Math.random() * (max + 1))}" aria-label="Pozice v balíčku">
        <div id="defuse-label" class="defuse-label"></div>
        <div class="defuse-quick">
            <button type="button" class="btn-secondary" data-pos="0">Navrch</button>
            <button type="button" class="btn-secondary" data-pos="${Math.min(1, max)}">2. shora</button>
            <button type="button" class="btn-secondary" data-pos="${Math.floor(max / 2)}">Doprostřed</button>
            <button type="button" class="btn-secondary" data-pos="${max}">Dospod</button>
        </div>
        <button type="button" id="defuse-confirm" class="btn-primary">Vrátit koťátko sem</button>`;
    const range = wrap.querySelector('#defuse-range');
    const out = wrap.querySelector('#defuse-label');
    const refresh = () => { out.textContent = `Pozice: ${label(Number(range.value))}`; };
    range.addEventListener('input', refresh);
    wrap.querySelectorAll('[data-pos]').forEach(b => b.addEventListener('click', () => { range.value = b.dataset.pos; refresh(); }));
    wrap.querySelector('#defuse-confirm').addEventListener('click', () => {
        send({ type: 'choose', position: Number(range.value) });
        closeModal('choice-modal');
    });
    refresh();
    return wrap;
}

// =========================================================================
// Odpočty (okno pro Nené, volba, limit tahu)
// =========================================================================
function setTimer(name, seconds, total) {
    if (seconds == null) { timers[name] = null; return; }
    timers[name] = { end: performance.now() + seconds * 1000, total: Math.max(total || seconds, 0.001) };
}

function startTimers(state) {
    const pa = state.pending_action;
    const pc = state.pending_choice;
    const prevAction = timers.action;
    setTimer('action', pa ? pa.seconds_left : null, prevAction && pa ? Math.max(prevAction.total, pa.seconds_left) : pa?.seconds_left);
    setTimer('choice', pc ? pc.seconds_left : null, pc?.seconds_left);
    if (state.status === 'playing' && state.turn_seconds_left != null) {
        timers.turn = state.turn_paused
            ? { paused: state.turn_seconds_left }
            : { end: performance.now() + state.turn_seconds_left * 1000, total: state.settings?.turn_seconds || state.turn_seconds_left };
    } else {
        timers.turn = null;
    }
    ensureTimerLoop();
    tickTimers();
    animatePendingBar();
}

// Odpočet v liště tahu: plynulá CSS animace od zbývajícího podílu k nule
// (okno pro Nené trvá jen chvilku, krokování po 200 ms by bylo trhané)
function animatePendingBar() {
    const bar = document.getElementById('pending-bar');
    if (!bar) return;
    const t = timers.action || timers.choice;
    bar.style.transition = 'none';
    if (!t || !t.end) { bar.style.width = '0%'; return; }
    const left = Math.max(0, (t.end - performance.now()) / 1000);
    bar.style.width = `${Math.min(100, (left / t.total) * 100)}%`;
    void bar.offsetWidth;  // přepočet stylu, aby přechod začal od aktuální šířky
    bar.style.transition = `width ${left}s linear`;
    bar.style.width = '0%';
}

function ensureTimerLoop() {
    if (!timerLoop) timerLoop = setInterval(tickTimers, 200);
}

function stopGameTimers() {
    timers.action = timers.choice = timers.turn = null;
    tickTimers();
}

function tickTimers() {
    updateReconnectCountdowns();
    const now = performance.now();
    const fraction = (t) => t && t.end ? Math.max(0, Math.min(1, (t.end - now) / (t.total * 1000))) : 0;
    const choiceBar = document.getElementById('choice-bar');
    if (choiceBar) choiceBar.style.width = `${Math.round(fraction(timers.choice) * 100)}%`;

    const turnEl = document.getElementById('turn-timer');
    if (turnEl) {
        const t = timers.turn;
        if (!t) {
            turnEl.classList.add('hidden');
        } else {
            const left = t.paused != null ? t.paused : Math.max(0, (t.end - now) / 1000);
            turnEl.textContent = `⏱️ ${Math.ceil(left)} s${t.paused != null ? ' (pozastaveno)' : ''}`;
            turnEl.classList.toggle('urgent', t.paused == null && left <= 10);
            turnEl.classList.remove('hidden');
        }
    }
}

// =========================================================================
// Modální okna
// =========================================================================
function showSeeFutureModal(cards) {
    const div = document.getElementById('modal-cards');
    if (!div) return;
    div.innerHTML = '';
    if (!cards.length) div.innerHTML = '<p>Balíček je prázdný</p>';
    cards.forEach((card, i) => {
        const el = buildCard(card);
        const badge = document.createElement('span');
        badge.className = 'card-order';
        badge.textContent = `${i + 1}.`;
        el.prepend(badge);
        div.appendChild(el);
    });
    openModal('see-future-modal');
}

function showExplosionEffect() {
    const overlay = document.getElementById('explosion-overlay');
    if (!overlay) return;
    document.body.classList.add('shake');
    overlay.classList.add('active');
    setTimeout(() => { overlay.classList.remove('active'); document.body.classList.remove('shake'); }, 1500);
}

// =========================================================================
// Ovládání
// =========================================================================
function initButtons() {
    const on = (id, fn) => document.getElementById(id)?.addEventListener('click', fn);

    on('main-title', () => window.location.reload());
    on('solo-btn', () => startFromHome('bots'));
    on('create-game-btn', () => startFromHome('friends'));
    on('join-btn', () => startFromHome('join'));
    document.getElementById('player-name')?.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') document.getElementById('join-btn')?.click();
    });
    document.getElementById('player-name')?.addEventListener('input', () => {
        document.getElementById('login-name')?.classList.remove('needs-name');
    });
    document.getElementById('player-password')?.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') document.getElementById('join-btn')?.click();
    });

    on('logout-btn', goHome);

    on('ready-btn', () => send({ type: 'set_ready', ready: !isReady }));
    on('leave-btn', goHome);
    on('leave-room-btn', goHome);
    on('invite-btn', copyInvite);
    on('add-bot-btn', () => send({ type: 'add_bot' }));
    on('rename-room-btn', openRenameForm);
    on('room-title', openRenameForm);
    on('rename-cancel-btn', closeRenameForm);
    document.getElementById('rename-room-form')?.addEventListener('submit', (e) => {
        e.preventDefault();
        submitRename();
    });
    document.getElementById('room-name-edit')?.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') { e.preventDefault(); closeRenameForm(); }
    });
    document.getElementById('players-list')?.addEventListener('click', (e) => {
        const btn = e.target.closest('[data-remove-bot]');
        if (btn) send({ type: 'remove_bot', player_id: btn.dataset.removeBot });
    });
    document.querySelectorAll('[data-setting]').forEach(input => {
        input.addEventListener('change', () => {
            const key = input.dataset.setting;
            let value = input.type === 'checkbox' ? input.checked : input.value;
            if (key === 'turn_seconds') value = Number(value);
            send({ type: 'update_settings', settings: { [key]: value } });
        });
    });

    on('draw-card-btn', () => send({ type: 'draw_card' }));
    on('restart-game-btn', () => send({ type: 'restart_game' }));
    on('combo-btn', () => {
        const active = !comboMode;
        resetCombo();
        comboMode = active;
        const btn = document.getElementById('combo-btn');
        btn.setAttribute('aria-pressed', active ? 'true' : 'false');
        btn.classList.toggle('active', active);
        btn.textContent = active ? '✖ Zrušit výběr' : '🃏 Kombinace';
        if (active) showError('Vyber 2 nebo 3 stejné karty, nebo 5 různých', 'info');
        if (currentGameState) updateGame(currentGameState);
    });
    on('play-combo-btn', playCombo);

    on('cancel-target-btn', () => { targetRequest = null; closeModal('target-modal'); });
    on('leave-game-btn', async () => {
        const ok = await showConfirm({
            title: 'Opustit hru?',
            message: 'Ze hry vypadneš a do této partie se už nevrátíš.\nOstatní hrají dál.',
            okText: 'Opustit hru', cancelText: 'Hrát dál', danger: true,
        });
        if (ok) goHome();
    });
    on('close-modal-btn', () => closeModal('see-future-modal'));
    on('history-btn', () => { renderHistory(); openModal('history-modal'); });
    on('close-history-btn', () => closeModal('history-modal'));
    on('rules-btn', () => openModal('rules-modal'));
    on('close-rules-btn', () => closeModal('rules-modal'));
    on('sound-btn', () => {
        soundOn = !soundOn;
        try { localStorage.setItem('sound', soundOn ? 'on' : 'off'); } catch (e) { /* ignore */ }
        updateSoundButton();
    });
}

async function copyInvite() {
    if (!currentLobbyId) return;
    const link = `${window.location.origin}/?room=${currentLobbyId}`;
    try {
        await navigator.clipboard.writeText(link);
        showError('Odkaz zkopírován – pošli ho spoluhráčům', 'info');
    } catch (e) {
        showError(`Pozvánka: ${link}`, 'info');
    }
}

// =========================================================================
// Průběh hry (poslední zprávy + celá historie)
// Části zprávy: text, { player: jméno }, { card: TYP, title? }
// Druhy: mine, other, private (jen ty), good, danger, warn
// =========================================================================
function clearMessages() {
    gameLog.length = 0;
    const div = document.getElementById('game-messages');
    if (div) div.innerHTML = '';
}

function renderLogParts(parts) {
    let plain = '';
    const html = parts.flat().map(part => {
        if (part == null || part === '') return '';
        if (typeof part === 'string') {
            plain += part;
            return escapeHtml(part);
        }
        if (part.player !== undefined) {
            plain += part.player;
            return `<strong class="log-player">${escapeHtml(part.player)}</strong>`;
        }
        const title = part.title || cardName(part.card);
        plain += title;
        const type = part.card ? ` card-chip-${String(part.card).toLowerCase()}` : '';
        return `<span class="card-chip${type}">${escapeHtml(title)}</span>`;
    }).join('');
    return { html, plain };
}

function logRow(entry) {
    const row = document.createElement('div');
    row.className = `message log-${entry.kind}`;
    row.title = entry.plain;
    const badge = entry.kind === 'private' ? '<span class="log-private-badge" title="Tuhle zprávu vidíš jen ty">jen ty</span>' : '';
    row.innerHTML = `<span class="message-icon" aria-hidden="true">${escapeHtml(entry.icon || '•')}</span>
        <span class="message-text">${entry.html}${badge}</span>
        <span class="message-time">${entry.time}</span>`;
    return row;
}

function logEvent(kind, icon, ...parts) {
    const { html, plain } = renderLogParts(parts);
    const time = new Date().toLocaleTimeString('cs-CZ', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    const entry = { kind, icon, html, plain, time };
    gameLog.push(entry);
    if (gameLog.length > MAX_HISTORY) gameLog.shift();
    const div = document.getElementById('game-messages');
    if (!div) return;
    div.insertBefore(logRow(entry), div.firstChild);
    while (div.children.length > MAX_CHAT_MESSAGES) div.removeChild(div.lastChild);
}

function renderHistory() {
    const list = document.getElementById('history-list');
    if (!list) return;
    list.innerHTML = '';
    if (!gameLog.length) list.innerHTML = '<p>Zatím se nic nestalo.</p>';
    [...gameLog].reverse().forEach(entry => list.appendChild(logRow(entry)));
}

// =========================================================================
// Odpočet návratu odpojených hráčů
// =========================================================================
const reconnectDeadlines = {};

function syncReconnectDeadlines(players) {
    const now = performance.now();
    players.forEach(p => {
        if (typeof p.reconnect_seconds_left === 'number') reconnectDeadlines[p.player_id] = now + p.reconnect_seconds_left * 1000;
        else delete reconnectDeadlines[p.player_id];
    });
    ensureTimerLoop();
}

function reconnectLeft(pid) {
    const d = reconnectDeadlines[pid];
    return d ? Math.max(0, Math.ceil((d - performance.now()) / 1000)) : null;
}

function reconnectBadge(pid) {
    const left = reconnectLeft(pid);
    return left == null ? '' : ` <span class="reconnect-countdown" data-reconnect-pid="${escapeHtml(pid)}">${left} s</span>`;
}

function updateReconnectCountdowns() {
    document.querySelectorAll('[data-reconnect-pid]').forEach(el => {
        const left = reconnectLeft(el.dataset.reconnectPid);
        el.textContent = left == null ? '' : `${left} s`;
    });
}
