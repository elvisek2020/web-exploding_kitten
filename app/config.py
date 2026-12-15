"""Konfigurace z proměnných prostředí.

Ostatní moduly čtou hodnoty za běhu přes `config.X` (ne `from config import X`),
aby je testy mohly měnit přes monkeypatch."""
import os


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()
APP_NAME = os.environ.get("APP_NAME", "").strip() or "Výbušná koťátka"

# Bez nastaveného hesla je admin režim vypnutý - žádné výchozí heslo v kódu
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
ADMIN_MAX_FAILED_ATTEMPTS = _int("ADMIN_MAX_FAILED_ATTEMPTS", 5)
ADMIN_LOCKOUT_SECONDS = _int("ADMIN_LOCKOUT_SECONDS", 900)

# Prázdné = WebSocket jen ze stejné domény, na které hra běží (Host / X-Forwarded-Host);
# "*" = libovolný web; jinak čárkami oddělený seznam originů
ALLOWED_ORIGINS = [o.strip().rstrip("/") for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
# Platnost tokenu od poslední aktivity hráče (klouzavě), 0 = bez expirace
TOKEN_EXPIRY_SECONDS = _int("TOKEN_EXPIRY_SECONDS", 3600)

# Limity a ochrana před zahlcením
MAX_PLAYER_NAME_LENGTH = _int("MAX_PLAYER_NAME_LENGTH", 20)
MAX_LOBBY_NAME_LENGTH = _int("MAX_LOBBY_NAME_LENGTH", 22)
MAX_WS_MESSAGE_SIZE = _int("MAX_WS_MESSAGE_SIZE", 4096)
MAX_CONNECTIONS_PER_IP = _int("MAX_CONNECTIONS_PER_IP", 10)
RATE_LIMIT_PER_SECOND = _int("RATE_LIMIT_PER_SECOND", 10)
MAX_LOBBIES = _int("MAX_LOBBIES", 10)
MAX_REGISTERED_PLAYERS = _int("MAX_REGISTERED_PLAYERS", 200)
# Registrace přežívají odpojení - bez limitu by šel server zaplnit z jedné IP
MAX_REGISTRATIONS_PER_IP = _int("MAX_REGISTRATIONS_PER_IP", MAX_CONNECTIONS_PER_IP)
MAX_LOBBIES_PER_IP = _int("MAX_LOBBIES_PER_IP", 3)
MAX_PLAYERS_PER_LOBBY = 5
MAX_SPECTATORS_PER_LOBBY = _int("MAX_SPECTATORS_PER_LOBBY", 10)

# Spojení
WS_AUTH_TIMEOUT = _float("WS_AUTH_TIMEOUT", 60)
WS_HEARTBEAT_TIMEOUT = _int("WS_HEARTBEAT_TIMEOUT", 45)
# Jak dlouho čeká místnost na návrat odpojeného hráče (ostatní vidí odpočet)
DISCONNECT_GRACE_SECONDS = _int("DISCONNECT_GRACE_SECONDS", 15)
LOBBY_INACTIVITY_TIMEOUT = _int("LOBBY_INACTIVITY_TIMEOUT", 1800)
# Úklid registrace odpojeného hráče mimo místnost
REGISTRY_DISCONNECT_TTL = _int("REGISTRY_DISCONNECT_TTL", 300)

# Herní časy
# Výchozí časový limit tahu pro nové místnosti (0 = bez limitu); lze změnit v místnosti
TURN_TIMEOUT_SECONDS = _int("TURN_TIMEOUT_SECONDS", 60)
# Jak dlouho mají hráči na zahrání Nené, než se akce vyhodnotí (0 = hned)
NOPE_WINDOW_SECONDS = _float("NOPE_WINDOW_SECONDS", 1.5)
# Volba hráče (kterou kartu dát, kam vrátit koťátko, co vzít z odhazovacího balíčku)
CHOICE_TIMEOUT_SECONDS = _float("CHOICE_TIMEOUT_SECONDS", 20)
# Odpojený hráč na tahu: po této době se za něj automaticky lízne
DISCONNECTED_TURN_SECONDS = _float("DISCONNECTED_TURN_SECONDS", 15)
GAME_TICK_SECONDS = 0.25
# Bot "přemýšlí" tolik sekund (+ náhodně až o polovinu víc), než zahraje, lízne nebo vybere
BOT_THINK_SECONDS = _float("BOT_THINK_SECONDS", 1.2)

# WebSocket close kódy (klient podle nich pozná, zda se má znovu připojit)
WS_CLOSE_CONNECTION_LOST = 4000
WS_CLOSE_REPLACED = 4001  # hráč se připojil z jiného okna/záložky
WS_CLOSE_ORIGIN_REJECTED = 4003
WS_CLOSE_AUTH_TIMEOUT = 4008
WS_CLOSE_TOO_MANY_CONNECTIONS = 4029

# Chybové kódy, podle kterých klient pozná neplatnou session
ERR_TOKEN_REQUIRED = "token_required"
ERR_INVALID_TOKEN = "invalid_token"
ERR_TOKEN_EXPIRED = "token_expired"
# Obnovení po restartu prohlížeče, ale hráč je připojený v jiném okně
ERR_SESSION_ACTIVE = "session_active"
