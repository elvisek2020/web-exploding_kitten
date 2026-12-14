// Nastaví motiv před vykreslením stránky (jinak by v tmavém režimu bliknula bílá).
// Samostatný soubor místo inline skriptu kvůli Content-Security-Policy.
try {
    var t = localStorage.getItem('theme');
    if (t === 'dark' || t === 'light') document.documentElement.setAttribute('data-theme', t);
} catch (e) { /* anonymní okno - volba se jen nezapamatuje */ }
