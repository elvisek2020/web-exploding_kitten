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


def player_name(player_id: Optional[str]) -> str:
    info = player_registry.get(player_id) if player_id else None
    return info.get("name", "?") if info else "?"


def reset() -> None:
    """Vyčistí veškerý stav (testy)."""
    for d in (lobbies, connected_clients, player_last_activity, disconnected_at,
              player_registry, token_map, ip_connections, admin_failures):
        d.clear()
