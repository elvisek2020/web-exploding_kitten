# Výbušná koťátka

Online webová hra inspirovaná hrou "Výbušná koťátka" (Exploding Kittens) - multi-lobby verze.

## 📋 Popis

Jednoduchá online hra pro 2-5 hráčů. Hráči si vybírají z herních místností (nebo si vytvoří vlastní) a hra běží v reálném čase pomocí WebSocket komunikace.

![Screenshot hry](images/screen-kotatka.png)

## ✨ Funkce

**Hra**
- ✅ 2–5 hráčů, více herních místností současně (výchozí max 10)
- ✅ Všechny akční karty (Zneškodni, Přeskoč, Zaútoč, Zamíchej, Pohlédni do budoucnosti, Tohle si vezmu, Nené, Změna směru) a kočičí karty
- ✅ **Kombinace karet** – 2 stejné (náhodná karta od hráče), 3 stejné (vyžádání konkrétní karty), 5 různých (karta z odhazovacího balíčku)
- ✅ **Okno pro Nené** – každá zahraná karta chvíli čeká s odpočtem; kdokoliv ji může zrušit, na Nené jde odpovědět dalším Nené
- ✅ **Zneškodni s výběrem pozice** – hráč tajně zvolí, kam koťátko vrátí
- ✅ **Tohle si vezmu** – kartu vybírá ten, kdo ji dává
- ✅ **Časový limit tahu** (volitelný) – po vypršení se za hráče lízne automaticky; odpojenému hráči už po krátké době, hra se nezasekne
- ✅ **Pravidla místnosti** – řetězení Zaútoč, časový limit, kočičí karty, Změna směru, těžší hra (koťátek jako hráčů)
- ✅ **Hra s boty** – zakladatel doplní místnost boty 🤖; hrají sami (Nené, krádeže, Pohlédni do budoucnosti) a vědí jen to, co by věděl hráč na jejich místě
- ✅ Náhodně vylosovaný začínající hráč
- ✅ **Diváci** – do rozehrané hry se dá připojit jako divák; po skončení si divák přisedne, pokud je místo

**Rozhraní**
- ✅ Výrazné upozornění „Jsi na tahu!“ se zvukem, vibrací a blikajícím titulkem záložky
- ✅ Stůl s dobíracím a odhazovacím balíčkem (naposledy zahraná karta), počtem koťátek a šancí na výbuch
- ✅ Průběh hry s ikonami, jmény a barevnými štítky karet (soukromé zprávy označené „jen ty“) a celou historií
- ✅ Pozvánka odkazem přímo do místnosti
- ✅ Okno „Jak hrát“ s pravidly a popisem karet
- ✅ Přehledná pravidla místnosti: sbalená ukazují shrnutí, rozbalená vypínače a výběr variant s popisem
- ✅ Vypnutí zvuku
- ✅ Přístupnost: ovládání karet klávesnicí, zoom stránky, hlášení změn pro čtečky
- ✅ Responzivní design pro mobil i desktop, ovládání dotykem

**Provoz a bezpečnost**
- ✅ Návrat po výpadku – při reloadu, pádu nebo zavření prohlížeče hráč zůstává v místnosti 15 s (ostatní vidí odpočet) a vrátí se přímo do rozehrané hry; po znovuotevření prohlížeče se hra nabídne k obnovení
- ✅ Převzetí hry z jiného okna nebo záložky (starší okno se odpojí), tlačítko „Opustit hru“
- ✅ Vlastní potvrzovací dialogy (Esc, fokus, neaktivní pozadí) místo `confirm()`
- ✅ Admin režim „Super Power“ (`/super_power`) – balíček, odebrání hráče, ukončení hry, smazání místnosti (jen s nastaveným `ADMIN_PASSWORD`, ochrana proti hádání hesla)
- ✅ Tajné informace (karty z Pohlédni do budoucnosti, předané karty, pozice vráceného koťátka, pořadí balíčku) dostává jen hráč, kterému patří
- ✅ Limity spojení, zpráv, registrací a místností na IP, Content-Security-Policy
- ✅ Automatické testy (pytest) spouštěné v CI před každým buildem

## 📖 Použití

### Základní workflow

1. **Úvodní stránka**: Zadejte své jméno (prohlížeč si ho pamatuje) a vyberte způsob hry:
   - **Hra proti botům** – zvolte počet soupeřů (1–4) a hra začne hned
   - **Hra s přáteli** – založí místnost, do které pošlete pozvánku 🔗 (zakladatel ji v místnosti přejmenuje kliknutím na název ✏️)
   - **Připojit se ke hře** – seznam místností, nové se zakládají jen na úvodu (s odkazem z pozvánky rovnou do pozvané místnosti)
2. **Výběr místnosti**: Ze seznamu se připojte do existující místnosti nebo se dívejte na rozehranou hru
3. **Lobby**: Počkejte na další hráče (minimálně 2, maximálně 5), případně místnost doplňte tlačítkem "🤖 Přidat bota", a klikněte na "Připraven"
4. **Hraní**:
   - Hrajte karty z ruky kliknutím na ně
   - Lízejte kartu z balíčku, pokud nemáte co hrát
   - Cíl: Přežít jako poslední živý hráč
5. **Konec hry**: Po dokončení hry můžete začít novou hru pomocí tlačítka "Začít novou hru", nebo se vrátit na úvod ("🏠 Zpět na úvod"; na úvod vede i odchod z místnosti)

### Herní pravidla

#### Průběh tahu

Na tahu zahraješ libovolně karet (nebo žádnou) a tah ukončíš **líznutím karty**. Každá zahraná karta nebo kombinace nejdřív čeká v **okně pro Nené** (výchozí 4 s, odpočet je vidět u všech). Až okno uplyne, akce se provede – nebo ne, pokud ji někdo zrušil.

#### Karty

- **Výbušné koťátko**: Pokud si ho lízneš a nemáš Zneškodni, vypadáváš ze hry. Vybuchlé koťátko se do balíčku nevrací.
- **Zneškodni**: Zachrání tě – použije se automaticky. Koťátko pak **tajně vrátíš do balíčku na místo, které si vybereš** (nestihneš-li to, vloží se náhodně). Pak tvůj tah končí.
- **Přeskoč**: Ukončíš jeden tah bez lízání.
- **Zaútoč**: Ukončíš tah bez lízání a další hráč musí odehrát víc tahů. Kolik, určují pravidla místnosti:
  - *o tah víc, než měl útočník* (výchozí) – řetězí se 2, 3, 4…
  - *2 tahy, při řetězení +2* – napadený, který zaútočí dál, předá zbývající tahy + 2
  - *vždy 2 tahy* – nic se nesčítá
- **Změna směru**: Otočí směr hry a ukončí tvůj tah (lze v pravidlech vypnout).
- **Zamíchej**: Zamíchá dobírací balíček.
- **Pohlédni do budoucnosti**: Uvidíš 3 vrchní karty balíčku (vidíš je jen ty).
- **Tohle si vezmu**: Vybraný hráč ti dá jednu kartu – **sám si vybere kterou** (nestihne-li to, vybere se náhodně).
- **Nené**: Zruší akci, která právě čeká v okně pro Nené. Na Nené jde odpovědět dalším Nené (sudý počet = akce platí).
- **Kočičí karty** (Mourek, Micka, Šmudla, Packa, Fousek): samy nic nedělají, slouží do kombinací (lze v pravidlech vypnout).

#### Kombinace

- **2 stejné karty**: vezmeš náhodnou kartu vybranému hráči.
- **3 stejné karty**: řekneš si o konkrétní kartu; pokud ji hráč má, musí ti ji dát.
- **5 různých karet**: vezmeš si libovolnou kartu z odhazovacího balíčku.

Kombinace jde složit z libovolných stejných karet (kromě Zneškodni) a dá se zrušit kartou Nené.

#### Časový limit tahu

V pravidlech místnosti jde nastavit 30 s – 2 min nebo bez limitu. Po vypršení se za hráče lízne automaticky. Když je hráč na tahu odpojený, lízne se za něj po 15 s (i bez limitu), takže hra nikdy nestojí. Během okna pro Nené a čekání na volbu se čas tahu zastaví.

#### Setup

- Každý hráč začíná se **7 kartami z balíčku + 1× Zneškodni**
- Výbušných koťátek je počet hráčů − 1 (v těžší hře tolik, kolik je hráčů)
- Začínající hráč se losuje

#### Známé odchylky od oficiálních pravidel

- Zaútoč se ve výchozím nastavení řetězí po jednom tahu (lze přepnout na oficiální +2)
- Kombinace 5 různých karet nesmí vzít karty, ze kterých byla právě složená

#### Cíl hry

Vyhrává poslední živý hráč.

## 🚀 Deployment

### Předpoklady

- Docker a Docker Compose

### Docker Compose

Aplikace je připravena pro spuštění pomocí Docker Compose. Konfigurace a tajné údaje se čtou ze souboru `.env` (necommituje se), vzor je v `.env.example`.

```bash
cp .env.example .env
# v .env nastavte ADMIN_PASSWORD, ALLOWED_ORIGINS a případně FORWARDED_ALLOW_IPS
```

#### Vývoj (lokální build)

V `docker-compose.yml` je aktivní sekce `build`.

```bash
docker compose up -d
```

Po změně kódu přestavte image:

```bash
docker compose up -d --build
```

Aplikace bude dostupná na `http://localhost:8080` (port 8080 je mapován na interní port 8000).

#### Produkce (image z GHCR)

V `docker-compose.yml` zakomentujte sekci `build` a odkomentujte `image: ghcr.io/elvisek2020/web-exploding_kitten:latest`.

```bash
docker compose up -d
```

Kontejner běží pod neprivilegovaným uživatelem (UID 1000) a má healthcheck na `GET /health`.

#### Admin heslo

Heslo pro admin režim Super Power se nastavuje **jen přes proměnnou prostředí** `ADMIN_PASSWORD` – v kódu žádné výchozí heslo není. Bez nastaveného hesla je admin režim vypnutý. Doporučená cesta je soubor `.env` vedle `docker-compose.yml` (viz `.env.example`); `.env` je v `.gitignore` i `.dockerignore`, takže se nedostane do repozitáře ani do image. Po 5 neúspěšných pokusech z jedné IP se admin přihlášení na 15 minut zablokuje.

#### Konfigurace (proměnné prostředí)

| Proměnná | Výchozí | Význam |
|---|---|---|
| `APP_NAME` | `Výbušná koťátka` | Název aplikace v titulku stránek a v hlavičce |
| `ADMIN_PASSWORD` | – (prázdné) | Heslo pro admin režim Super Power. **Bez nastavení je admin režim vypnutý.** V produkci dlouhé náhodné heslo. |
| `ADMIN_MAX_FAILED_ATTEMPTS` | `5` | Počet chybných pokusů o admin heslo z jedné IP, po kterém se přihlášení admina zablokuje |
| `ADMIN_LOCKOUT_SECONDS` | `900` | Jak dlouho blokace admin přihlášení trvá |
| `LOG_LEVEL` | `INFO` | Úroveň logování (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`) |
| `ALLOWED_ORIGINS` | – | Povolené originy pro CORS a WebSocket (čárkami oddělený seznam). Nenastavené = jen stejná doména, na které hra běží (porovnává se s `Host`, resp. `X-Forwarded-Host`). Pokud reverse proxy hlavičku `Host` přepisuje, nastavte konkrétní doménu. `*` = libovolný web |
| `TOKEN_EXPIRY_SECONDS` | `3600` | Platnost reconnect tokenu od poslední aktivity hráče (0 = bez expirace) |
| `DISCONNECT_GRACE_SECONDS` | `15` | Jak dlouho po výpadku spojení zůstává hráč v místnosti/hře (ostatní vidí odpočet), pak vypadne |
| `WS_HEARTBEAT_TIMEOUT` | `45` | Po kolika sekundách bez ping zprávy se spojení považuje za mrtvé |
| `WS_AUTH_TIMEOUT` | `60` | Do kolika sekund se musí nové spojení přihlásit, jinak se zavře |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | IP reverse proxy, jejímž `X-Forwarded-For` hlavičkám server věří (nutné za proxy, jinak limity počítají všechny hráče jako jednu IP) |
| `MAX_CONNECTIONS_PER_IP` | `10` | Max. souběžných WebSocket spojení z jedné IP |
| `MAX_REGISTRATIONS_PER_IP` | = `MAX_CONNECTIONS_PER_IP` | Max. přihlášených hráčů z jedné IP (opuštěné registrace se uvolňují automaticky) |
| `REGISTRY_DISCONNECT_TTL` | `300` | Po kolika sekundách se uklidí registrace odpojeného hráče mimo místnost |
| `MAX_LOBBIES_PER_IP` | `3` | Max. místností založených z jedné IP |
| `RATE_LIMIT_PER_SECOND` | `10` | Max. zpráv za sekundu z jedné IP |
| `MAX_LOBBIES` | `10` | Max. počet místností |
| `MAX_REGISTERED_PLAYERS` | `200` | Strop registrovaných hráčů (ochrana paměti) |
| `MAX_PLAYER_NAME_LENGTH` | `20` | Max. délka jména hráče |
| `MAX_LOBBY_NAME_LENGTH` | `22` | Max. délka názvu místnosti |
| `LOBBY_INACTIVITY_TIMEOUT` | `1800` | Po kolika sekundách neaktivity se místnost smaže |
| `TURN_TIMEOUT_SECONDS` | `60` | Výchozí časový limit tahu pro nové místnosti (0 = bez limitu; místnost si ho může změnit) |
| `NOPE_WINDOW_SECONDS` | `1.5` | Jak dlouho čeká zahraná karta na Nené (0 = provede se hned); boti na Nené reagují v první třetině okna |
| `CHOICE_TIMEOUT_SECONDS` | `20` | Čas na volbu hráče (kterou kartu dát, kam vrátit koťátko, co vzít z odhazovacího balíčku) |
| `DISCONNECTED_TURN_SECONDS` | `15` | Po kolika sekundách se za odpojeného hráče na tahu lízne automaticky |
| `BOT_THINK_SECONDS` | `1.2` | Jak dlouho bot „přemýšlí“ před tahem, volbou nebo Nené (+ náhodně až o polovinu víc) |
| `MAX_SPECTATORS_PER_LOBBY` | `10` | Max. počet diváků v jedné místnosti |
| `MAX_WS_MESSAGE_SIZE` | `4096` | Max. velikost WebSocket zprávy v bajtech (tvrdý strop 16 KiB drží i uvicorn přes `--ws-max-size`) |
| `TZ` | `Europe/Prague` | Časová zóna kontejneru |

Pro produkci za reverse proxy nezapomeňte na `FORWARDED_ALLOW_IPS` (IP proxy v docker síti), konkrétní `ALLOWED_ORIGINS` a v compose odkomentovanou síť `proxy_network`.

#### Update aplikace

```bash
docker compose pull
docker compose up -d
```

#### Rollback na konkrétní verzi

V `docker-compose.yml` změňte image tag:

```yaml
services:
  vybusna-kotatka:
    image: ghcr.io/elvisek2020/web-exploding_kitten:sha-<commit-sha>
```

### GitHub Container Registry (GHCR)

Aplikace je dostupná jako Docker image z GitHub Container Registry:

- **Latest**: `ghcr.io/elvisek2020/web-exploding_kitten:latest`
- **Konkrétní commit**: `ghcr.io/elvisek2020/web-exploding_kitten:sha-<commit-sha>`

Image staví GitHub Actions (`.github/workflows/docker.yml`) při každém pushi do `main` nebo ručně (`workflow_dispatch`): nejdřív proběhnou testy, teprve po jejich úspěchu se postaví multi-arch image (`linux/amd64`, `linux/arm64`) a nahraje do GHCR.

Image je **veřejný** (public), takže není potřeba autentizace pro pull.

---

## 🔧 Technická dokumentace

### 🏗️ Architektura

Aplikace je postavena jako **real-time multiplayer hra** s následujícími charakteristikami:

- **Multi-lobby systém**: Hráči si vybírají z více herních místností, každá má vlastní herní session
- **WebSocket komunikace**: Veškerá real-time komunikace probíhá přes WebSocket
- **State-less frontend**: Frontend pouze zobrazuje stav přijatý ze serveru
- **Server-side validace**: Veškerá herní logika a validace probíhá na serveru
- **In-memory storage**: Všechna data jsou uložena v RAM (žádná databáze)
- **Reconnect s grace period**: Hráč, kterému spadne spojení, zůstává v místnosti po dobu `DISCONNECT_GRACE_SECONDS`; ostatním se zobrazuje jako „Odpojen(a)“ s odpočtem. Je-li na tahu, po `DISCONNECT_GRACE_SECONDS`/`DISCONNECTED_TURN_SECONDS` se za něj lízne nebo vypadne, takže hra nestojí. Token je uložený i v `localStorage`, takže se hráč vrátí i po zavření nebo pádu prohlížeče (pokud je hra otevřená v jiném okně, nabídne se její převzetí).
- **Soukromé informace jen dotčeným hráčům**: karty z Pohlédni do budoucnosti, předané karty a pozici vráceného koťátka vidí jen zúčastnění; pořadí balíčku se klientům neposílá.

### Technický stack

**Backend:**

- FastAPI (Python 3.11+)
- WebSockets pro real-time komunikaci
- Uvicorn jako ASGI server
- Python logging s konfigurovatelnou úrovní

**Frontend:**

- Vanilla JavaScript (ES6+)
- HTML5 + CSS3
- WebSocket API

**Deployment:**

- Docker
- Docker Compose

### 📁 Struktura projektu

```
web-exploding_kitten/
├── app/                       # balíček aplikace (v kontejneru /app/app, spouští se app.main:app)
│   ├── main.py                # FastAPI aplikace: stránky, chybové stránky, úlohy na pozadí, WebSocket endpoint
│   ├── handlers.py            # Obsluha WebSocket zpráv (jedna funkce na typ zprávy)
│   ├── game_flow.py           # Průběh hry: okno pro Nené, volby, časový limit, odchody hráčů
│   ├── bots.py                # Boti: rozhodování (čisté funkce) a tahy z herního časovače
│   ├── game_logic.py          # Pravidla hry (čistá logika bez sítě)
│   ├── models.py              # Datové modely (Lobby, GameSession, Player, Card, RoomSettings)
│   ├── messaging.py           # Odesílání zpráv a skládání stavu hry pro jednotlivé hráče
│   ├── connections.py         # Výpadky spojení, heartbeat, úklid na pozadí
│   ├── security.py            # Rate limit, admin heslo, čištění vstupů, bezpečnostní hlavičky
│   ├── state.py               # Stav serveru v paměti
│   ├── config.py              # Konfigurace z proměnných prostředí
│   ├── data/decks/base.json   # Konfigurace balíčku
│   └── static/
│       ├── index.html         # Šablona stránky (hráč i Super Power; {{APP_NAME}} apod. dosadí server)
│       ├── app.js             # Frontend
│       ├── super_power.js     # Doplněk pro admin rozhraní
│       ├── style.css          # Styly (barvy přes tokeny --color-…)
│       ├── version.json       # Verze aplikace RRRRMMDD.HHMM (mění se ručně)
│       ├── cards/placeholder/ # Obrázky akčních karet (PNG)
│       ├── cards/cats/        # Obrázky kočičích karet (PNG)
│       └── sounds/            # Zvukové soubory (mp3 + wav)
├── tests/                     # pytest: herní logika, WebSocket API, bezpečnost, boti
├── generate_sounds.py         # Pomocný skript na placeholder zvuky
├── requirements.txt           # Python závislosti
├── requirements-dev.txt       # Závislosti pro testy
├── pytest.ini
├── .env.example               # Vzor konfigurace (.env se necommituje)
├── Dockerfile
├── docker-compose.yml
└── README.md
```

### 🔧 API dokumentace

#### WebSocket endpoint

**URL**: `/ws` (`wss://` za HTTPS). Zprávy jsou JSON objekty s polem `type`. Klient posílá každých 15 s `ping`.

**Klient → server**

| `type` | Pole | Význam |
|---|---|---|
| `join` | `name`, `password`? | Přihlášení (heslo jen pro Super Power) |
| `reconnect` | `token`, `resume`? | Návrat po výpadku spojení; `resume: true` = obnovení po restartu prohlížeče (když hráč hraje v jiném okně, server vrátí `session_active` místo převzetí) |
| `logout` | – | Odhlášení |
| `list_lobbies` | – | Seznam místností |
| `create_lobby` | `name`?, `bots`? | Založení místnosti; s `bots` (1–4) rovnou s boty a hra hned začne |
| `join_lobby` | `lobby_id`, `spectate`? | Vstup do místnosti (`spectate: true` = divák) |
| `leave_room` | – | Odchod z místnosti |
| `set_ready` | `ready` | Připravenost; hra začne, když jsou připraveni všichni (2–5) |
| `rename_lobby` | `name` | Přejmenování místnosti (jen zakladatel) |
| `update_settings` | `settings` | Pravidla místnosti (jen zakladatel, před hrou) |
| `add_bot` / `remove_bot` | – / `player_id` | Přidání a odebrání bota (jen zakladatel, před hrou; zruší připravenost lidí) |
| `play_card` | `card_id`, `target_player_id`? | Zahrání karty; Nené se hraje stejně |
| `play_combo` | `card_ids`, `target_player_id`?, `named_type`? | Kombinace 2, 3 nebo 5 karet |
| `draw_card` | – | Líznutí karty (konec tahu) |
| `choose` | `card_id` / `position` | Volba: karta pro Tohle si vezmu / z odhazovacího balíčku, pozice koťátka |
| `restart_game` | – | Nová hra po skončení |
| `remove_player`, `view_deck`, `end_game`, `delete_lobby` | | Jen Super Power |

**Server → klient (hlavní)**

| `type` | Význam |
|---|---|
| `join_ok`, `reconnect_ok`, `lobby_list`, `lobby_joined`, `lobby_left`, `lobby_state` | Přihlášení a místnosti |
| `game_state` | Celý stav hry pro daného hráče (vlastní ruka, veřejné informace, odpočty v `seconds_left`) |
| `action_pending`, `nope_played`, `action_resolved` | Zahraná karta, Nené, vyhodnocení |
| `see_future`, `card_received`, `card_lost`, `kitten_placed`, `card_drawn` | Soukromé zprávy jen pro dotčeného hráče |
| `choice_resolved`, `player_drew`, `auto_draw`, `player_died`, `exploding_kitten_defused`, `game_end` | Události hry (`player_drew` = soupeř si lízl, bez karty) |
| `player_disconnected`, `player_reconnected`, `player_left` | Výpadek, návrat a odchod hráče (`reason`: `left`, `timeout`, `disconnected`) |
| `error` | Chyba; `code` `token_required` / `invalid_token` / `token_expired` = neplatná session (klient se odhlásí), `session_active` = hra je otevřená v jiném okně |

WebSocket close kódy: `4000` spojení ztraceno, `4001` hru převzalo jiné okno (klient se znovu nepřipojuje), `4003` nepovolený origin, `4008` nepřihlášeno včas, `4029` moc spojení z jedné IP.

### 💻 Vývoj

#### Přidání nových funkcí

1. **Backend změny**:

   - Pravidla hry: `app/game_logic.py` (čistá logika, testy v `tests/test_game_logic.py`)
   - Průběh hry a časovače: `app/game_flow.py`
   - Nová zpráva od klienta: funkce v `app/handlers.py` a záznam v tabulce `HANDLERS`
   - Datové modely: `app/models.py`, konfigurace: `app/config.py`
2. **Frontend změny**:

   - UI logika: `app/static/app.js` (admin rozhraní `app/static/super_power.js`)
   - HTML struktura: `app/static/index.html`
   - Styly: `app/static/style.css` (používejte box-style komponenty, žádné inline styly - CSP)
3. **Po změně statických souborů** zvyšte verzi v `app/static/version.json` (`RRRRMMDD.HHMM`), jinak prohlížeče drží staré CSS a JS

#### Testování

Automatické testy (pytest) pokrývají herní logiku, WebSocket API a bezpečnost (únik herních tajemství, admin režim, validaci vstupů, limity). Běží i v CI před každým buildem image.

```bash
pip install -r requirements-dev.txt
pytest
```

Bez lokálního Pythonu 3.12 lze testy spustit v kontejneru:

```bash
docker run --rm -v "$PWD":/src -w /src python:3.12-slim sh -c "pip install -q -r requirements-dev.txt && pytest -p no:cacheprovider"
```

- **Multiplayer ručně**: Otevřete aplikaci ve více prohlížečích nebo anonymních oknech (nová záložka téhož prohlížeče nabídne převzetí už přihlášeného hráče – zvolte „Nový hráč“)
- **Logy**: Sledujte serverové logy pomocí `docker logs vybusna-kotatka -f`

#### Debugging

- Nastavte `LOG_LEVEL=DEBUG` v `docker-compose.yml` pro detailní logy
- Server loguje všechny důležité události s timestampy
- Frontend loguje chyby do konzole prohlížeče

#### Úroveň logování (`LOG_LEVEL`)

- `DEBUG` - zobrazí všechny logy včetně detailních debug informací (vývoj)
- `INFO` - zobrazí informační logy (výchozí, vhodné pro testování)
- `WARNING` - zobrazí pouze varování a chyby (doporučeno pro produkci)
- `ERROR` - zobrazí pouze chyby (minimální logování)
- `CRITICAL` - zobrazí pouze kritické chyby

Pro produkci doporučujeme nastavit `LOG_LEVEL=WARNING` nebo `LOG_LEVEL=ERROR`.

### 🎨 UI/UX

- Boxové komponenty, barvy přes tokeny (`--color-…`); hra má jeden vzhled, bez přepínání světlého a tmavého režimu
- Žádné inline styly ani skripty (Content-Security-Policy `script-src 'self'`)
- Popis karty se zobrazí po najetí myší, dlouhém podržení na mobilu nebo klávesou Enter
- Karty jdou ovládat klávesnicí (Tab, Enter/mezerník); `Escape` zavře informační okna

### 📚 Další zdroje

- [FastAPI dokumentace](https://fastapi.tiangolo.com/)
- [WebSocket API](https://developer.mozilla.org/en-US/docs/Web/API/WebSocket)
- [Docker dokumentace](https://docs.docker.com/)

## 📄 Licence

Tento projekt je vytvořen pro vzdělávací účely.
