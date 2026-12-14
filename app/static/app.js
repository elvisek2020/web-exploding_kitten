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
const MAX_CHAT_MESSAGES = 4;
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
// Motiv (Systém / Světlý / Tmavý) - konvence web-app-footer
// =========================================================================
let themeColorMetas = null;

function setThemeColor(mode) {
    const current = document.querySelectorAll('meta[name="theme-color"]');
    if (themeColorMetas === null) themeColorMetas = Array.from(current, m => m.cloneNode());
    current.forEach(m => m.remove());
    if (mode === 'auto' && themeColorMetas.length) {
        themeColorMetas.forEach(m => document.head.appendChild(m.cloneNode()));
        return;
    }
    const meta = document.createElement('meta');
    meta.name = 'theme-color';
    meta.content = getComputedStyle(document.documentElement).getPropertyValue('--color-bg').trim();
    document.head.appendChild(meta);
}

function setTheme(mode) {
    const root = document.documentElement;
    if (mode === 'light' || mode === 'dark') {
        root.setAttribute('data-theme', mode);
        try { localStorage.setItem('theme', mode); } catch (e) { /* ignore */ }
    } else {
        mode = 'auto';
        root.removeAttribute('data-theme');
        try { localStorage.removeItem('theme'); } catch (e) { /* ignore */ }
    }
    document.querySelectorAll('[data-theme-option]').forEach(btn => {
        const active = btn.dataset.themeOption === mode;
        btn.classList.toggle('is-active', active);
        btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
    setThemeColor(mode);
}

// =========================================================================
// Start
// =========================================================================
window.addEventListener('DOMContentLoaded', () => {
    token = sessionStorage.getItem('token');
    playerId = sessionStorage.getItem('player_id');
    playerName = sessionStorage.getItem('player_name');

    // Pozvánka: /?room=<id> - po přihlášení se rovnou připojíme
    const params = new URLSearchParams(window.location.search);
    const room = params.get('room');
    if (room && /^[0-9a-f]{4,32}$/.test(room)) {
        pendingInvite = room;
        sessionStorage.setItem('invite_room', room);
        clearInviteFromUrl();
    } else {
        pendingInvite = sessionStorage.getItem('invite_room');
    }
    if (pendingInvite) document.getElementById('invite-hint')?.classList.remove('hidden');

    const nameInput = document.getElementById('player-name');
    if (playerName && nameInput) nameInput.value = playerName;

    let storedTheme = 'auto';
    try { storedTheme = localStorage.getItem('theme') || 'auto'; } catch (e) { /* ignore */ }
    setTheme(storedTheme);
    updateSoundButton();
    initButtons();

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

function connectWebSocket(joinMessage) {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    ws = new WebSocket(`${protocol}//${window.location.host}/ws`);

    ws.onopen = () => {
        reconnectDelay = 1000;
        if (pingInterval) clearInterval(pingInterval);
        pingInterval = setInterval(() => send({ type: 'ping' }), 15000);
        if (token) send({ type: 'reconnect', token });
        else if (joinMessage) send(joinMessage);
    };

    ws.onmessage = (event) => {
        let message;
        try { message = JSON.parse(event.data); } catch (e) { console.error('Parse error:', e); return; }
        handleMessage(message);
    };

    ws.onerror = () => { if (!token) showError('Chyba připojení'); };

    ws.onclose = (event) => {
        if (pingInterval) { clearInterval(pingInterval); pingInterval = null; }
        if (event.code === 4003 || event.code === 4029) {
            showError(event.code === 4029 ? 'Příliš mnoho připojení' : 'Připojení odmítnuto');
            return;
        }
        if (token) {
            if (currentLobbyId) showError('Spojení přerušeno, připojuji znovu…', 'info');
            // Při výpadku serveru nebušit do něj každou sekundu donekonečna
            setTimeout(() => { if (token) connectWebSocket(); }, reconnectDelay);
            reconnectDelay = Math.min(reconnectDelay * 2, 30000);
        }
    };
}

// =========================================================================
// Zprávy ze serveru
// =========================================================================
function handleMessage(m) {
    switch (m.type) {
        case 'pong':
            return;

        case 'join_ok':
            playerId = m.player_id;
            playerName = m.name;
            token = m.token;
            sessionStorage.setItem('player_id', playerId);
            sessionStorage.setItem('token', token);
            sessionStorage.setItem('player_name', playerName);
            sessionStorage.setItem('is_super_power', m.is_super_power ? 'true' : '');
            showScreen('lobby-browser-screen');
            return;

        case 'reconnect_ok':
            playerId = m.player_id;
            playerName = m.name;
            sessionStorage.setItem('is_super_power', m.is_super_power ? 'true' : '');
            return;

        case 'lobby_list':
            updateLobbyBrowser(m.lobbies || []);
            if (pendingInvite) acceptInvite(m.lobbies || []);
            if (!currentLobbyId) showScreen('lobby-browser-screen');
            return;

        case 'lobby_joined':
            currentLobbyId = m.lobby_id;
            pendingInvite = null;
            sessionStorage.removeItem('invite_room');
            isSpectator = !!m.spectator;
            setText('room-title', m.lobby_name);
            clearMessages();
            showScreen('lobby-screen');
            return;

        case 'lobby_left':
            leaveRoomLocally();
            return;

        case 'error':
            showError(m.message || 'Nastala chyba');
            // Session se zahazuje jen při chybě tokenu (kód od serveru, ne text chyby)
            if (token && m.code === 'auth') {
                clearSession();
                if (ws) ws.onclose = null;
                showScreen('login-screen');
            }
            return;

        case 'lobby_state': {
            currentRoomState = m;
            updateLobby(m);
            const onGame = visibleScreen() === 'game-screen';
            if (m.status === 'waiting' || !onGame) {
                if (m.status === 'waiting') { currentGameState = null; stopTimers(); }
                if (m.status === 'waiting' || !currentGameState) showScreen('lobby-screen');
            }
            return;
        }

        case 'game_state': {
            const wasLobby = visibleScreen() === 'lobby-screen';
            currentGameState = m;
            isSpectator = !!m.you_are_spectator;
            showScreen('game-screen');
            updateGame(m);
            if (wasLobby && m.status === 'playing') {
                clearMessages();
                addMessage('🎲 Hra začíná!', 'success');
                playSound('game_start');
            }
            return;
        }

        case 'action_pending': {
            const a = m.action;
            const own = a.player_id === playerId;
            addMessage(`${a.player_name} hraje ${describeAction(a)}`, 'success', own ? 'own-public' : 'other');
            if (!own) beep(520, 0.08);
            return;
        }

        case 'nope_played':
            addMessage(`🙅 ${m.player_name} hraje Nené – akce je ${m.cancelled ? 'zrušená' : 'zase platná'}`,
                'error', m.player_id === playerId ? 'own-public' : 'other');
            beep(330, 0.12);
            return;

        case 'action_resolved':
            describeResolution(m);
            return;

        case 'see_future':
            showSeeFutureModal(m.cards || []);
            return;

        case 'card_received':
            addMessage(`✅ Získáváš kartu: ${m.card.title} (od: ${m.from_name})`, 'success', 'own');
            return;

        case 'card_lost':
            addMessage(`❌ Přicházíš o kartu: ${m.card.title} (bere: ${m.to_name})`, 'error', 'own');
            return;

        case 'choice_resolved':
            describeChoice(m);
            return;

        case 'kitten_placed': {
            const pos = m.position === 0 ? 'úplně navrch' : m.position >= m.pile_size - 1 ? 'úplně dospod' : `jako ${m.position + 1}. kartu shora`;
            addMessage(`🤫 Koťátko je zpátky v balíčku – ${pos}`, 'defused', 'own');
            return;
        }

        case 'auto_draw':
            addMessage(`⏱️ Čas vypršel – za hráče ${m.player_name} se lízalo automaticky`, 'error',
                m.player_id === playerId ? 'own' : 'other');
            return;

        case 'card_drawn':
            addMessage(`Líznutá karta: ${m.card.title}`, 'success', 'own');
            return;

        case 'player_died':
            addMessage(`💀 ${m.player_name} vybuchuje a vypadává ze hry!`, 'died');
            playSound('exploding_kitten');
            if (m.player_id === playerId) showExplosionEffect();
            return;

        case 'exploding_kitten_defused':
            if (m.player_id === playerId) {
                addMessage('🛡️ Zneškodňuješ Výbušné koťátko! Teď ho vrať do balíčku.', 'defused');
                playSound('defused');
            } else {
                addMessage(`🛡️ ${m.player_name} zneškodňuje Výbušné koťátko a vrací ho do balíčku`, 'defused');
            }
            return;

        case 'game_end':
            addMessage(m.winner_name ? `🎉 Vítězství: ${m.winner_name}!` : '🏁 Hra skončila', 'success');
            playSound('game_end');
            return;

        case 'leave_ok':
            clearSession();
            if (ws) { ws.onclose = null; ws.close(); ws = null; }
            showScreen('login-screen');
            return;

        case 'you_were_removed':
            leaveRoomLocally();
            showError(m.message || 'Byli jste odebráni');
            return;

        case 'player_removed':
            addMessage(`🚪 ${m.player_name} už není ve hře (odebrání správcem)`, 'error');
            return;

        case 'deck_view':
            if (typeof window.showDeckModal === 'function') window.showDeckModal(m.cards || []);
            return;
    }
}

function describeAction(a) {
    const target = a.target_name ? ` → ${a.target_name}` : '';
    if (a.kind === 'card') return `${cardName(a.card_type)}${target}`;
    if (a.kind === 'pair') return `kombinaci 2 karet (${cardName(a.card_types[0])})${target}`;
    if (a.kind === 'triple') return `kombinaci 3 karet${target} a chce kartu ${cardName(a.named_type)}`;
    if (a.kind === 'five') return 'kombinaci 5 různých karet';
    return 'kartu';
}

function describeResolution(m) {
    const a = m.action;
    if (m.cancelled) {
        addMessage(`🚫 ${describeAction(a)} – zrušeno kartou Nené`, 'error');
        return;
    }
    if (a.kind === 'card' && a.card_type === 'ATTACK' && m.next_player_name) {
        addMessage(`⚔️ ${m.next_player_name} musí odehrát ${m.turns} ${czPlural(m.turns, 'tah', 'tahy', 'tahů')}`, 'success');
    } else if (a.kind === 'card' && a.card_type === 'REVERSE') {
        addMessage(`🔄 Směr hry je teď ${m.reverse_direction ? 'dozadu' : 'dopředu'}`, 'success');
    } else if (a.kind === 'card' && a.card_type === 'SHUFFLE') {
        addMessage('🔀 Balíček je zamíchaný', 'success');
    } else if (m.transfer && m.transfer.to_id !== playerId && m.transfer.from_id !== playerId) {
        addMessage(`🤲 ${m.transfer.to_name} bere kartu hráči ${m.transfer.from_name}`, 'success', 'other');
    } else if (m.missed) {
        addMessage(`🤷 ${describeAction(a)} – bez úspěchu`, 'error');
    }
}

function describeChoice(m) {
    const auto = m.auto ? ' (čas vypršel, vybráno náhodně)' : '';
    if (m.kind === 'favor' && m.player_id !== playerId) {
        addMessage(`🤲 ${m.player_name} dává kartu hráči ${m.to_name}${auto}`, 'success', 'other');
    } else if (m.kind === 'defuse' && m.player_id !== playerId) {
        addMessage(`🤫 ${m.player_name} tajně vrací koťátko do balíčku${auto}`, 'defused', 'other');
    } else if (m.kind === 'five' && m.card) {
        addMessage(`♻️ ${m.player_name} bere z odhazovacího balíčku: ${m.card.title}${auto}`, 'success',
            m.player_id === playerId ? 'own-public' : 'other');
    }
    if (m.auto && m.player_id === playerId) addMessage('⏱️ Nestihl jsi vybrat – vybráno náhodně', 'error', 'own');
}

// =========================================================================
// Obrazovky a pomocné funkce
// =========================================================================
function showScreen(screenId) {
    document.querySelectorAll('.screen').forEach(s => s.classList.add('hidden'));
    document.getElementById(screenId)?.classList.remove('hidden');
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
    stopTimers();
    showScreen('lobby-browser-screen');
}

function clearSession() {
    ['token', 'player_id', 'is_super_power'].forEach(k => sessionStorage.removeItem(k));
    token = null;
    playerId = null;
    currentLobbyId = null;
    currentRoomState = null;
    currentGameState = null;
    stopTimers();
}

let toastTimeout = null;

// Na přihlašovací obrazovce se chyba ukáže pod formulářem, jinde jako toast
function showError(message, kind = 'error') {
    const onLogin = visibleScreen() === 'login-screen';
    const target = onLogin ? document.getElementById('login-error') : getToast();
    if (!target) return;
    target.textContent = message;
    target.classList.toggle('info', kind === 'info');
    target.classList.add('show');
    clearTimeout(toastTimeout);
    toastTimeout = setTimeout(() => target.classList.remove('show'), 4000);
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

function openModal(id) { document.getElementById(id)?.classList.add('show'); }
function closeModal(id) { document.getElementById(id)?.classList.remove('show'); }

// =========================================================================
// Seznam místností
// =========================================================================
function updateLobbyBrowser(lobbies) {
    const list = document.getElementById('lobbies-list');
    if (!list) return;
    list.innerHTML = '';
    if (lobbies.length === 0) {
        list.innerHTML = '<div class="no-lobbies">Žádné místnosti. Vytvoř novou!</div>';
        return;
    }
    const statusMap = { waiting: 'Čeká na hráče', playing: 'Probíhá hra', finished: 'Hra skončila' };
    const isSuperPower = sessionStorage.getItem('is_super_power') === 'true';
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
        div.querySelector('.btn-delete-lobby')?.addEventListener('click', (e) => {
            e.stopPropagation();
            if (confirm(`Smazat místnost "${lobby.name}"?`)) send({ type: 'delete_lobby', lobby_id: lobby.lobby_id });
        });
        list.appendChild(div);
    });
}

function acceptInvite(lobbies) {
    const room = pendingInvite;
    pendingInvite = null;
    sessionStorage.removeItem('invite_room');
    document.getElementById('invite-hint')?.classList.add('hidden');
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

function updateLobby(room) {
    const list = document.getElementById('players-list');
    if (list) {
        list.innerHTML = '';
        room.players.forEach(player => {
            const div = document.createElement('div');
            div.className = `player-item ${player.ready ? 'ready' : ''}`;
            div.dataset.playerId = player.player_id;
            const owner = player.player_id === room.owner_id ? ' <span title="Zakladatel místnosti">👑</span>' : '';
            const me = player.player_id === playerId ? ' <span class="me-tag">(ty)</span>' : '';
            let status = player.ready ? '✓ Připraven' : 'Čeká…';
            if (room.status !== 'waiting') status = player.alive !== false ? 'Ve hře' : 'Vypadl';
            div.innerHTML = `<div class="player-item-left"><span class="player-name">${escapeHtml(player.name)}</span>${owner}${me}</div>
                <span class="ready-status">${status}</span>`;
            list.appendChild(div);
        });
    }

    const spectators = room.spectators || [];
    setText('spectators-line', spectators.length ? `👀 Diváci: ${spectators.map(s => s.name).join(', ')}` : '');
    toggle('spectators-line', spectators.length > 0);

    // Pravidla - mění jen zakladatel, dokud se nehraje
    const canEdit = room.owner_id === playerId && room.status === 'waiting';
    document.querySelectorAll('[data-setting]').forEach(input => {
        const value = room.settings?.[input.dataset.setting];
        if (input.type === 'checkbox') input.checked = !!value;
        else input.value = String(value);
        input.disabled = !canEdit;
    });
    setText('settings-note', canEdit ? 'Změna pravidel zruší připravenost všech hráčů.' : 'Pravidla nastavuje zakladatel místnosti 👑.');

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
            status.textContent = 'Čekáme na další hráče – pošli jim pozvánku 🔗';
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
        else if (player.connected === false) status = '<div class="player-status disconnected">📴 Odpojen(a)</div>';
        else if (player.player_id === chooser) status = '<div class="player-status choosing">🤔 Vybírá…</div>';
        else if (player.player_id === state.winner_id) status = '<div class="player-status winner">🏆 Vítězství</div>';
        div.innerHTML = `
            <div class="player-name">${escapeHtml(player.name)}${owner}${player.player_id === playerId ? ' <span class="me-tag">(ty)</span>' : ''}</div>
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
    const current = state.players.find(p => p.player_id === state.current_player_id);
    if (banner) {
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
        banner.textContent = text;
        banner.className = cls;
        banner.classList.toggle('hidden', !text);
    }

    const pending = document.getElementById('pending-banner');
    const pa = state.pending_action;
    const pc = state.pending_choice;
    if (pending) {
        let text = '';
        if (pa) {
            const canNope = !isSpectator && me?.alive && (me.hand || []).some(c => c.type === 'NOPE');
            text = `${pa.player_name} hraje ${describeAction(pa)}`;
            if (pa.nopes) text += pa.cancelled ? ' – zatím ZRUŠENO Nené' : ' – Nené přebito dalším Nené';
            if (canNope) text += pa.nopes ? ' · Můžeš odpovědět dalším Nené' : ' · Můžeš zahrát Nené!';
            else text += ' · čeká se na Nené…';
            pending.classList.toggle('can-nope', canNope);
        } else if (pc) {
            const texts = {
                favor: `${pc.chooser_name} vybírá kartu pro hráče ${pc.beneficiary_name}`,
                defuse: `${pc.chooser_name} tajně vrací Výbušné koťátko do balíčku`,
                five: `${pc.chooser_name} vybírá kartu z odhazovacího balíčku`,
            };
            text = `🤔 ${texts[pc.kind] || 'Čeká se na volbu hráče'}`;
            pending.classList.remove('can-nope');
        }
        setText('pending-text', text);
        pending.classList.toggle('hidden', !text);
        pending.classList.toggle('cancelled', !!pa?.cancelled);
    }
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
        <div class="card-title">${escapeHtml(card.title)}</div>
        ${mini ? '' : `<div class="card-description">${escapeHtml(card.description)}</div>`}`;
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

        // Popis karty jde zobrazit vždy (i u karet, které teď nejdou zahrát)
        let pressTimer = null;
        let longPress = false;
        el.addEventListener('touchstart', () => {
            longPress = false;
            pressTimer = setTimeout(() => { longPress = true; el.classList.toggle('show-description'); }, 450);
        }, { passive: true });
        el.addEventListener('touchend', () => clearTimeout(pressTimer));
        el.addEventListener('touchmove', () => clearTimeout(pressTimer), { passive: true });
        el.addEventListener('click', (e) => {
            if (longPress) { longPress = false; e.preventDefault(); return; }
            if (active) onCardActivated(card);
        });
        el.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                if (active) onCardActivated(card);
                else el.classList.toggle('show-description');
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
    openModal('target-modal');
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
    openModal('choice-modal');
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
    if (!timerLoop) timerLoop = setInterval(tickTimers, 200);
    tickTimers();
}

function stopTimers() {
    timers.action = timers.choice = timers.turn = null;
    if (timerLoop) clearInterval(timerLoop);
    timerLoop = null;
}

function tickTimers() {
    const now = performance.now();
    const fraction = (t) => t && t.end ? Math.max(0, Math.min(1, (t.end - now) / (t.total * 1000))) : 0;
    const bar = document.getElementById('pending-bar');
    if (bar) bar.style.width = `${Math.round((timers.action ? fraction(timers.action) : fraction(timers.choice)) * 100)}%`;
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

function renderHistory() {
    const list = document.getElementById('history-list');
    if (!list) return;
    list.innerHTML = '';
    if (!gameLog.length) list.innerHTML = '<p>Zatím se nic nestalo.</p>';
    [...gameLog].reverse().forEach(h => {
        const row = document.createElement('div');
        row.className = `message ${h.type} ${h.owner}`.trim();
        row.innerHTML = `<span class="message-time">${h.time}</span><span class="message-text">${escapeHtml(h.text)}</span>`;
        list.appendChild(row);
    });
}

// =========================================================================
// Ovládání
// =========================================================================
function initButtons() {
    const on = (id, fn) => document.getElementById(id)?.addEventListener('click', fn);

    on('main-title', () => window.location.reload());
    on('join-btn', () => {
        const name = document.getElementById('player-name')?.value.trim();
        if (!name) { showError('Zadej jméno'); return; }
        const msg = { type: 'join', name };
        const pwd = document.getElementById('player-password')?.value.trim();
        if (isAdminPage && pwd) msg.password = pwd;
        // Nové přihlášení - stará session (např. po restartu serveru) se zahodí
        clearSession();
        if (ws) { ws.onclose = null; ws.close(); ws = null; }
        connectWebSocket(msg);
    });
    document.getElementById('player-name')?.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') document.getElementById('join-btn')?.click();
    });
    document.getElementById('player-password')?.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') document.getElementById('join-btn')?.click();
    });

    on('create-lobby-btn', () => {
        const input = document.getElementById('new-lobby-name');
        send({ type: 'create_lobby', name: input ? input.value.trim() : '' });
        if (input) input.value = '';
    });
    document.getElementById('new-lobby-name')?.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') document.getElementById('create-lobby-btn')?.click();
    });
    on('logout-btn', () => {
        if (ws?.readyState === WebSocket.OPEN) send({ type: 'logout' });
        else { clearSession(); showScreen('login-screen'); }
    });

    on('ready-btn', () => send({ type: 'set_ready', ready: !isReady }));
    on('leave-btn', () => send({ type: 'leave_room' }));
    on('leave-room-btn', () => send({ type: 'leave_room' }));
    on('invite-btn', copyInvite);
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
    document.addEventListener('click', (e) => {
        const btn = e.target.closest('[data-theme-option]');
        if (btn) setTheme(btn.dataset.themeOption);
    });
    // Escape zavře informační okna (volbu ne - na tu se čeká)
    document.addEventListener('keydown', (e) => {
        if (e.key !== 'Escape') return;
        ['see-future-modal', 'history-modal', 'rules-modal', 'target-modal', 'view-deck-modal'].forEach(closeModal);
        targetRequest = null;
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
// =========================================================================
function clearMessages() {
    gameLog.length = 0;
    const div = document.getElementById('game-messages');
    if (div) div.innerHTML = '';
}

function addMessage(text, type = '', owner = '') {
    const time = new Date().toLocaleTimeString('cs-CZ', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    gameLog.push({ time, text, type, owner });
    if (gameLog.length > MAX_HISTORY) gameLog.shift();
    const div = document.getElementById('game-messages');
    if (!div) return;
    const m = document.createElement('div');
    m.className = `message ${type} ${owner}`.trim();
    m.title = text;
    m.innerHTML = `<span class="message-time">${time}</span><span class="message-text">${escapeHtml(text)}</span>`;
    div.insertBefore(m, div.firstChild);
    while (div.children.length > MAX_CHAT_MESSAGES) div.removeChild(div.lastChild);
}
