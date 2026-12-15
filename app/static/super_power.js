'use strict';
// Admin režim Super Power - načítá se jen na /super_power. Rozšiřuje app.js
// přes háčky window.onRoomRendered / onGameRendered (nic nepřepisuje).
// Všechna oprávnění hlídá server; tady je jen ovládání.

function isAdmin() {
    return storageGet(sessionStorage, 'is_super_power') === 'true';
}

// Tlačítko pro odebrání hráče v místnosti (párování podle player_id)
window.onRoomRendered = function (room) {
    if (!isAdmin()) return;
    document.querySelectorAll('#players-list .player-item').forEach(item => {
        const p = room.players.find(x => x.player_id === item.dataset.playerId);
        if (!p || p.player_id === playerId || p.is_super_power || item.querySelector('.remove-player-btn, .remove-bot-btn')) return;
        const btn = document.createElement('button');
        btn.className = 'remove-player-btn btn-secondary';
        btn.type = 'button';
        btn.textContent = '✕';
        btn.title = `Odebrat hráče ${p.name}`;
        btn.setAttribute('aria-label', `Odebrat hráče ${p.name}`);
        btn.addEventListener('click', async (e) => {
            e.stopPropagation();
            const ok = await showConfirm({ title: 'Odebrat hráče?', message: `Hráč ${p.name} bude odebrán z místnosti.`,
                okText: 'Odebrat', danger: true });
            if (ok) send({ type: 'remove_player', target_player_id: p.player_id });
        });
        item.querySelector('.player-item-left')?.prepend(btn);
    });
};

// Panel administrace během hry
window.onGameRendered = function (state) {
    const box = document.querySelector('.super-power-box');
    if (box) box.classList.toggle('hidden', !(isAdmin() && state.status === 'playing'));
    const list = document.getElementById('admin-players');
    if (!list || !isAdmin()) return;
    list.innerHTML = '';
    state.players.filter(p => p.player_id !== playerId && !p.is_super_power).forEach(p => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'btn-secondary';
        btn.textContent = `✕ ${p.name}`;
        btn.addEventListener('click', async () => {
            const ok = await showConfirm({ title: 'Odebrat hráče?', message: `Hráč ${p.name} bude odebrán ze hry.`,
                okText: 'Odebrat', danger: true });
            if (ok) send({ type: 'remove_player', target_player_id: p.player_id });
        });
        list.appendChild(btn);
    });
};

window.showDeckModal = function (cards) {
    const div = document.getElementById('deck-cards');
    if (!div) return;
    div.innerHTML = '';
    if (!cards.length) div.innerHTML = '<p>Balíček je prázdný</p>';
    cards.forEach((card, i) => {
        const el = buildCard(card, { mini: true });
        const badge = document.createElement('span');
        badge.className = 'card-order';
        badge.textContent = `${i + 1}.`;
        el.prepend(badge);
        div.appendChild(el);
    });
    openModal('view-deck-modal');
};

document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('end-game-btn')?.addEventListener('click', async () => {
        if (!isAdmin()) return;
        const ok = await showConfirm({ title: 'Ukončit hru?', message: 'Hra skončí předčasně pro všechny hráče.',
            okText: 'Ukončit hru', danger: true });
        if (ok) send({ type: 'end_game' });
    });
    document.getElementById('view-deck-btn')?.addEventListener('click', () => {
        if (isAdmin()) send({ type: 'view_deck' });
    });
    document.getElementById('close-deck-modal-btn')?.addEventListener('click', () => closeModal('view-deck-modal'));
});
