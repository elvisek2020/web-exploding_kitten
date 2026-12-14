"""Stav serveru v paměti (žádná databáze)."""
from collections import defaultdict
from typing import Dict, Optional

from fastapi import WebSocket

from . import config
from .models import Lobby

lobbies: Dict[str, Lobby] = {}
connected_clients: Dict[str, WebSocket] = {}
player_last_activity: Dict[str, float] = {}
# player_id -> čas odpojení během běžící hry (grace period pro reconnect)
disconnected_at: Dict[str, float] = {}
# player_id -> {name, token, is_super_power, token_created_at, lobby_id, ip, disconnected_at}
player_registry: Dict[str, dict] = {}
token_map: Dict[str, str] = {}
ip_connections: Dict[str, int] = defaultdict(int)
# IP -> časy neúspěšných pokusů o admin heslo
admin_failures: Dict[str, list] = {}


def _make_rate_limiter():
    from .security import RateLimiter
    return RateLimiter(config.RATE_LIMIT_PER_SECOND)


rate_limiter = _make_rate_limiter()


def get_player_lobby(player_id: Optional[str]) -> Optional[Lobby]:
    info = player_registry.get(player_id) if player_id else None
    lobby_id = info.get("lobby_id") if info else None
    return lobbies.get(lobby_id) if lobby_id else None


def registrations_from_ip(ip: str) -> int:
    return sum(1 for info in player_registry.values() if info.get("ip") == ip)


def lobbies_from_ip(ip: str) -> int:
    return sum(1 for lobby in lobbies.values() if lobby.creator_ip == ip)


def is_stale_registration(player_id: str, info: dict) -> bool:
    """Registrace bez aktivního spojení a mimo místnost - lze ji uvolnit."""
    return player_id not in connected_clients and not info.get("lobby_id")


def drop_registration(player_id: str) -> None:
    info = player_registry.pop(player_id, None)
    if info and info.get("token"):
        token_map.pop(info["token"], None)


def evict_oldest_stale_registration(ip: Optional[str] = None) -> bool:
    """Uvolní nejstarší opuštěnou registraci (volitelně jen z dané IP), aby
    opuštěné registrace neblokovaly místo novým hráčům."""
    candidates = [(info.get("disconnected_at", 0), pid) for pid, info in player_registry.items()
                  if is_stale_registration(pid, info) and (ip is None or info.get("ip") == ip)]
    if not candidates:
        return False
    drop_registration(min(candidates)[1])
    return True


def default_lobby_name() -> str:
    used = {lobby.name for lobby in lobbies.values()}
    n = 1
    while f"Místnost {n}" in used:
        n += 1
    return f"Místnost {n}"


def is_admin(player_id: Optional[str]) -> bool:
    info = player_registry.get(player_id) if player_id else None
    return bool(info and info.get("is_super_power"))


def player_name(player_id: Optional[str]) -> str:
    info = player_registry.get(player_id) if player_id else None
    return info.get("name", "?") if info else "?"


def reset() -> None:
    """Vyčistí veškerý stav (testy)."""
    for d in (lobbies, connected_clients, player_last_activity, disconnected_at,
              player_registry, token_map, ip_connections, admin_failures):
        d.clear()
