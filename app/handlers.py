"""Obsluha WebSocket zpráv - jedna funkce na typ zprávy (tabulka HANDLERS)."""
import logging
import secrets
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, Dict, Optional

from fastapi import WebSocket

from . import bots, config, connections, game_flow, state
from .messaging import (broadcast_lobby_list, broadcast_to_lobby, send_game_state,
                        send_lobby_list_to, send_room_state, send_to)
from .models import TURN_TIME_OPTIONS, CardType, GameStatus, Lobby, Player, RoomSettings
from .security import (admin_locked_out, check_admin_password, clean_text, record_admin_failure,
                       str_field, str_list_field)

logger = logging.getLogger("exploding_kittens")

CLOSE = object()  # handler vrací CLOSE, když se má spojení ukončit


class ClientError(Exception):
    """Chyba pro klienta; `code` rozlišuje chyby, na které klient reaguje (auth)."""

    def __init__(self, message: str, code: Optional[str] = None):
        super().__init__(message)
        self.code = code


@dataclass
class Conn:
    ws: WebSocket
    ip: str
    player_id: Optional[str] = None


# ---------------------------------------------------------------------------
# Pomocné kontroly
# ---------------------------------------------------------------------------
def _login(conn: Conn) -> dict:
    info = state.player_registry.get(conn.player_id) if conn.player_id else None
    if not info:
        raise ClientError("Nejste přihlášeni")
    return info


def _lobby(conn: Conn) -> Lobby:
    _login(conn)
    lobby = state.get_player_lobby(conn.player_id)
    if not lobby:
        raise ClientError("Nejste v žádné místnosti")
    return lobby


def _is_admin(conn: Conn) -> bool:
    info = state.player_registry.get(conn.player_id) if conn.player_id else None
    return bool(info and info.get("is_super_power"))


def _touch(lobby: Lobby) -> None:
    lobby.last_activity = time.time()


def _new_player(player_id: str) -> Player:
    info = state.player_registry[player_id]
    return Player(player_id=player_id, name=info["name"], token=info["token"],
                  is_super_power=info.get("is_super_power", False))


# ---------------------------------------------------------------------------
# Přihlášení
# ---------------------------------------------------------------------------
async def handle_join(conn: Conn, data: dict):
    if conn.player_id:
        raise ClientError("Již jste přihlášeni")
    name = clean_text(data.get("name"))
    raw_password = data.get("password")
    password = raw_password.strip() if isinstance(raw_password, str) else ""

    if not name:
        raise ClientError("Jméno je povinné")
    if len(name) > config.MAX_PLAYER_NAME_LENGTH:
        raise ClientError(f"Jméno je příliš dlouhé (max {config.MAX_PLAYER_NAME_LENGTH} znaků)")

    is_super_power = False
    if password:
        if admin_locked_out(conn.ip):
            logger.warning("Admin login blocked: too many failed attempts (ip=%s)", conn.ip)
            raise ClientError("Příliš mnoho neúspěšných pokusů, zkuste to později")
        if not config.ADMIN_PASSWORD:
            raise ClientError("Admin režim není na serveru povolen")
        if not check_admin_password(password):
            record_admin_failure(conn.ip)
            logger.warning("Invalid admin password attempt (ip=%s)", conn.ip)
            raise ClientError("Nesprávné heslo")
        state.admin_failures.pop(conn.ip, None)
        is_super_power = True

    # Jméno drží jen aktivní hráči - opuštěnou registraci (bez spojení a mimo
    # místnost) může převzít nový hráč
    owner = next((pid for pid, i in state.player_registry.items()
                  if i["name"].lower() == name.lower()), None)
    if owner:
        if state.is_stale_registration(owner, state.player_registry[owner]):
            state.drop_registration(owner)
        else:
            raise ClientError("Jméno je již obsazené")
    if (state.registrations_from_ip(conn.ip) >= config.MAX_REGISTRATIONS_PER_IP
            and not state.evict_oldest_stale_registration(ip=conn.ip)):
        logger.warning("Rejected join: registration limit for %s", conn.ip)
        raise ClientError("Z této sítě je přihlášeno příliš mnoho hráčů, zkuste to později")
    if (len(state.player_registry) >= config.MAX_REGISTERED_PLAYERS
            and not state.evict_oldest_stale_registration()):
        raise ClientError("Server je plný, zkuste to později")

    player_id = secrets.token_hex(16)
    token = secrets.token_urlsafe(32)
    now = time.time()
    state.player_registry[player_id] = {
        "name": name, "token": token, "is_super_power": is_super_power,
        "token_created_at": now, "last_seen": now, "lobby_id": None, "ip": conn.ip,
    }
    state.token_map[token] = player_id
    state.connected_clients[player_id] = conn.ws
    state.player_last_activity[player_id] = time.time()
    conn.player_id = player_id
    logger.info("Player joined: %s (id=%s, super=%s)", name, player_id, is_super_power)

    await conn.ws.send_json({"type": "join_ok", "player_id": player_id, "name": name,
                             "token": token, "is_super_power": is_super_power})
    await send_lobby_list_to(player_id)


async def handle_reconnect(conn: Conn, data: dict):
    token = str_field(data, "token")
    if not token:
        raise ClientError("Token je povinný", code=config.ERR_TOKEN_REQUIRED)
    player_id = state.token_map.get(token)
    info = state.player_registry.get(player_id) if player_id else None
    if not info:
        raise ClientError("Neplatný token", code=config.ERR_INVALID_TOKEN)
    if conn.player_id and conn.player_id != player_id:
        # Přepnutí identity na živém spojení by osiřelo původního hráče
        raise ClientError("Již jste přihlášeni")
    if connections.token_expired(info):
        raise ClientError("Token vypršel, přihlaš se znovu", code=config.ERR_TOKEN_EXPIRED)

    old_ws = state.connected_clients.get(player_id)
    if data.get("resume") is True and old_ws is not None and old_ws is not conn.ws:
        # Obnovení po restartu prohlížeče, ale hráč hraje v jiném okně -
        # bez výslovného souhlasu ho nepřebírat
        await conn.ws.send_json({"type": "error", "code": config.ERR_SESSION_ACTIVE,
                                 "message": "Tvoje hra je otevřená v jiném okně",
                                 "player_name": info["name"]})
        return

    conn.player_id = player_id
    state.connected_clients[player_id] = conn.ws
    if old_ws is not None and old_ws is not conn.ws:
        # Hráče nesmí ovládat dvě spojení najednou - starší se zavře
        # (klient podle kódu pozná, že se nemá znovu připojovat)
        logger.info("Closing superseded connection of player %s", player_id)
        try:
            await old_ws.close(code=config.WS_CLOSE_REPLACED)
        except Exception:
            pass
    now = time.time()
    state.player_last_activity[player_id] = now
    state.disconnected_at.pop(player_id, None)
    info.pop("disconnected_at", None)
    info["last_seen"] = now
    info["ip"] = conn.ip
    logger.info("Player reconnected: %s (id=%s)", info["name"], player_id)
    await conn.ws.send_json({"type": "reconnect_ok", "player_id": player_id, "name": info["name"],
                             "is_super_power": info.get("is_super_power", False)})

    lobby = state.get_player_lobby(player_id)
    if not lobby:
        info["lobby_id"] = None
        await send_lobby_list_to(player_id)
        return
    player = lobby.session.get_player(player_id)
    s = lobby.session
    if player:
        was_disconnected = not player.connected
        player.connected = True
        if was_disconnected and s.status != GameStatus.WAITING:
            await broadcast_to_lobby(lobby, {"type": "player_reconnected", "player_id": player_id,
                                             "player_name": player.name})
        if (s.status == GameStatus.PLAYING and s.current_player_id == player_id
                and not s.pending_action and not s.pending_choice):
            game_flow.start_clock(s, now)
    await conn.ws.send_json({"type": "lobby_joined", "lobby_id": lobby.lobby_id,
                             "lobby_name": lobby.name, "spectator": player is None})
    await send_room_state(lobby)
    if s.status != GameStatus.WAITING:
        await send_game_state(lobby)


async def handle_logout(conn: Conn, data: dict):
    if conn.player_id:
        await connections.leave_lobby(conn.player_id)
        token = state.player_registry.pop(conn.player_id, {}).get("token")
        if token:
            state.token_map.pop(token, None)
        state.connected_clients.pop(conn.player_id, None)
        state.player_last_activity.pop(conn.player_id, None)
        await broadcast_lobby_list()
    await conn.ws.send_json({"type": "leave_ok"})
    conn.player_id = None
    return CLOSE


# ---------------------------------------------------------------------------
# Místnosti
# ---------------------------------------------------------------------------
async def handle_list_lobbies(conn: Conn, data: dict):
    _login(conn)
    await send_lobby_list_to(conn.player_id)


async def handle_create_lobby(conn: Conn, data: dict):
    info = _login(conn)
    if info.get("lobby_id"):
        raise ClientError("Již jste v místnosti")
    if len(state.lobbies) >= config.MAX_LOBBIES:
        raise ClientError(f"Maximální počet místností ({config.MAX_LOBBIES}) dosažen")
    if state.lobbies_from_ip(conn.ip) >= config.MAX_LOBBIES_PER_IP:
        raise ClientError(f"Z této sítě lze založit nejvýše {config.MAX_LOBBIES_PER_IP} místnosti")
    # Hra proti botům z úvodní stránky: místnost rovnou s boty, hra začne hned
    bot_count = data.get("bots")
    if bot_count is not None and (not isinstance(bot_count, int) or isinstance(bot_count, bool)
                                  or not 1 <= bot_count < config.MAX_PLAYERS_PER_LOBBY):
        raise ClientError("Neplatný počet botů")

    default_name = f"{info['name']} proti botům" if bot_count else state.default_lobby_name()
    name = clean_text(data.get("name")) or default_name
    name = name[:config.MAX_LOBBY_NAME_LENGTH].strip()
    lobby_id = secrets.token_hex(4)
    while lobby_id in state.lobbies:
        lobby_id = secrets.token_hex(4)
    lobby = Lobby(lobby_id=lobby_id, name=name, creator_ip=conn.ip, owner_id=conn.player_id)
    default_turn = config.TURN_TIMEOUT_SECONDS
    lobby.session.settings = RoomSettings(
        turn_seconds=default_turn if default_turn in TURN_TIME_OPTIONS else 60)
    owner = _new_player(conn.player_id)
    lobby.session.players.append(owner)
    for _ in range(bot_count or 0):
        bots.add_bot(lobby)
    if bot_count:
        owner.ready = True
    state.lobbies[lobby_id] = lobby
    info["lobby_id"] = lobby_id
    logger.info("Lobby created: %s (%s) by %s, bots=%d", name, lobby_id, info["name"], bot_count or 0)

    await conn.ws.send_json({"type": "lobby_joined", "lobby_id": lobby_id, "lobby_name": name,
                             "spectator": False})
    await send_room_state(lobby)
    if not (bot_count and await game_flow.maybe_start_game(lobby)):
        await broadcast_lobby_list()


async def handle_join_lobby(conn: Conn, data: dict):
    info = _login(conn)
    if info.get("lobby_id"):
        raise ClientError("Již jste v místnosti")
    lobby_id = str_field(data, "lobby_id")
    lobby = state.lobbies.get(lobby_id) if lobby_id else None
    if not lobby:
        raise ClientError("Místnost neexistuje")
    s = lobby.session
    spectate = data.get("spectate") is True

    if not spectate:
        if s.status != GameStatus.WAITING:
            raise ClientError("V této místnosti již probíhá hra")
        if len(s.players) >= config.MAX_PLAYERS_PER_LOBBY:
            raise ClientError(f"Místnost je plná (max {config.MAX_PLAYERS_PER_LOBBY})")
        s.players.append(_new_player(conn.player_id))
    else:
        if len(lobby.spectators) >= config.MAX_SPECTATORS_PER_LOBBY:
            raise ClientError("Místnost už má plno diváků")
        lobby.spectators.append(conn.player_id)
    info["lobby_id"] = lobby.lobby_id
    _touch(lobby)
    logger.info("Player %s joined lobby %s (spectator=%s)", info["name"], lobby.name, spectate)

    await conn.ws.send_json({"type": "lobby_joined", "lobby_id": lobby.lobby_id,
                             "lobby_name": lobby.name, "spectator": spectate})
    await send_room_state(lobby)
    if s.status != GameStatus.WAITING:
        await send_game_state(lobby)
    await broadcast_lobby_list()


async def handle_leave_room(conn: Conn, data: dict):
    _login(conn)
    in_lobby = state.get_player_lobby(conn.player_id) is not None
    if in_lobby:
        await connections.leave_lobby(conn.player_id)
    await conn.ws.send_json({"type": "lobby_left"})
    if in_lobby:
        await send_lobby_list_to(conn.player_id)


async def handle_set_ready(conn: Conn, data: dict):
    lobby = _lobby(conn)
    s = lobby.session
    player = s.get_player(conn.player_id)
    if not player:
        raise ClientError("Diváci se nepřipravují - počkej na další hru")
    if s.status != GameStatus.WAITING:
        raise ClientError("Hra už běží")
    player.ready = bool(data.get("ready", False))
    _touch(lobby)
    await send_room_state(lobby)
    await game_flow.maybe_start_game(lobby)


async def handle_rename_lobby(conn: Conn, data: dict):
    """Zakladatel přejmenuje místnost (název vidí hráči i seznam místností)."""
    lobby = _lobby(conn)
    if conn.player_id != lobby.owner_id:
        raise ClientError("Místnost může přejmenovat jen zakladatel")
    name = clean_text(data.get("name"))[:config.MAX_LOBBY_NAME_LENGTH].strip()
    if not name:
        raise ClientError("Zadej název místnosti")
    if name != lobby.name:
        logger.info("Lobby %s renamed: %s -> %s", lobby.lobby_id, lobby.name, name)
        lobby.name = name
        _touch(lobby)
        await send_room_state(lobby)
        await broadcast_lobby_list()


async def handle_update_settings(conn: Conn, data: dict):
    lobby = _lobby(conn)
    if conn.player_id != lobby.owner_id:
        raise ClientError("Pravidla může měnit jen zakladatel místnosti")
    if lobby.session.status != GameStatus.WAITING:
        raise ClientError("Pravidla nelze měnit během hry")
    settings = data.get("settings")
    if not isinstance(settings, dict):
        raise ClientError("Neplatné nastavení")
    lobby.session.settings.update(settings)
    # Po změně pravidel musí všichni (lidé) znovu potvrdit připravenost
    for p in lobby.session.players:
        p.ready = p.is_bot
    _touch(lobby)
    await send_room_state(lobby)


async def handle_restart_game(conn: Conn, data: dict):
    lobby = _lobby(conn)
    s = lobby.session
    if s.status != GameStatus.FINISHED:
        raise ClientError("Novou hru lze začít až po skončení té současné")
    _touch(lobby)
    logger.info("Game restart in lobby %s by %s", lobby.lobby_id, conn.player_id)
    s.status = GameStatus.WAITING
    for p in s.players:
        p.ready = p.is_bot  # boti jsou připravení vždy
        p.alive = True
        p.hand = []
    s.draw_pile = []
    s.discard_pile = []
    s.pending_turns = {}
    s.pending_action = None
    s.pending_choice = None
    s.current_player_id = None
    s.reverse_direction = False
    s.turn_deadline = None
    s.turn_paused_remaining = None
    s.winner_id = None
    # Diváci si přisednou, pokud je místo
    while lobby.spectators and len(s.players) < config.MAX_PLAYERS_PER_LOBBY:
        pid = lobby.spectators.pop(0)
        if pid in state.player_registry:
            s.players.append(_new_player(pid))
    humans = [p for p in s.players if not p.is_bot]
    if not lobby.owner_id and humans:
        lobby.owner_id = humans[0].player_id
    await send_room_state(lobby)
    await broadcast_lobby_list()


def _owner_lobby_waiting(conn: Conn) -> Lobby:
    lobby = _lobby(conn)
    if conn.player_id != lobby.owner_id:
        raise ClientError("Boty může přidávat a odebírat jen zakladatel místnosti")
    if lobby.session.status != GameStatus.WAITING:
        raise ClientError("Během hry nelze měnit hráče")
    return lobby


def _players_changed(lobby: Lobby) -> None:
    """Změna sestavy: lidé znovu potvrdí připravenost (jinak by se hra mohla
    spustit hned po přidání vždy připraveného bota)."""
    for p in lobby.session.players:
        p.ready = p.is_bot
    _touch(lobby)


async def handle_add_bot(conn: Conn, data: dict):
    lobby = _owner_lobby_waiting(conn)
    if len(lobby.session.players) >= config.MAX_PLAYERS_PER_LOBBY:
        raise ClientError(f"Místnost je plná (max {config.MAX_PLAYERS_PER_LOBBY})")
    bots.add_bot(lobby)
    _players_changed(lobby)
    await send_room_state(lobby)
    await broadcast_lobby_list()


async def handle_remove_bot(conn: Conn, data: dict):
    lobby = _owner_lobby_waiting(conn)
    target_id = str_field(data, "player_id")
    target = lobby.session.get_player(target_id) if target_id else None
    if not target or not target.is_bot:
        raise ClientError("Bot nenalezen")
    lobby.session.players.remove(target)
    state.drop_registration(target.player_id)
    _players_changed(lobby)
    await send_room_state(lobby)
    await broadcast_lobby_list()


# ---------------------------------------------------------------------------
# Hra
# ---------------------------------------------------------------------------
def _player(lobby: Lobby, conn: Conn) -> Optional[Player]:
    return lobby.session.get_player(conn.player_id)


async def handle_play_card(conn: Conn, data: dict):
    lobby = _lobby(conn)
    player = _player(lobby, conn)
    card_id = str_field(data, "card_id")
    if not card_id:
        raise ClientError("Karta není v ruce")
    card = next((c for c in player.hand if c.id == card_id), None) if player else None
    if card and card.type == CardType.NOPE:
        await game_flow.play_nope(lobby, player, card_id)
        return
    await game_flow.play_action(lobby, player, [card_id], str_field(data, "target_player_id"))


async def handle_play_combo(conn: Conn, data: dict):
    lobby = _lobby(conn)
    card_ids = str_list_field(data, "card_ids", max_items=5)
    if not card_ids:
        raise ClientError("Neplatný výběr karet")
    await game_flow.play_action(lobby, _player(lobby, conn), card_ids,
                                str_field(data, "target_player_id"), str_field(data, "named_type"))


async def handle_draw_card(conn: Conn, data: dict):
    lobby = _lobby(conn)
    await game_flow.draw(lobby, _player(lobby, conn))


async def handle_choose(conn: Conn, data: dict):
    lobby = _lobby(conn)
    payload = {"card_id": str_field(data, "card_id"), "position": data.get("position")}
    await game_flow.choose(lobby, _player(lobby, conn), payload)


# ---------------------------------------------------------------------------
# Admin (Super Power)
# ---------------------------------------------------------------------------
async def handle_remove_player(conn: Conn, data: dict):
    _login(conn)
    if not _is_admin(conn):
        raise ClientError("Nemáte oprávnění")
    lobby = _lobby(conn)
    target_id = str_field(data, "target_player_id")
    target = lobby.session.get_player(target_id) if target_id else None
    if not target:
        raise ClientError("Hráč nenalezen")
    if target.is_super_power:
        raise ClientError("Nelze odebrat admina")
    await send_to(target_id, {"type": "you_were_removed",
                              "message": "Byli jste odebráni z místnosti administrátorem"})
    await broadcast_to_lobby(lobby, {"type": "player_removed", "player_id": target_id,
                                     "player_name": target.name})
    await connections.leave_lobby(target_id, reason="removed")


async def handle_view_deck(conn: Conn, data: dict):
    if not _is_admin(conn):
        return
    lobby = state.get_player_lobby(conn.player_id)
    if not lobby or lobby.session.status != GameStatus.PLAYING:
        return
    await conn.ws.send_json({"type": "deck_view",
                             "cards": [c.to_dict() for c in lobby.session.draw_pile],
                             "count": len(lobby.session.draw_pile)})


async def handle_end_game(conn: Conn, data: dict):
    if not _is_admin(conn):
        return
    lobby = state.get_player_lobby(conn.player_id)
    if not lobby or lobby.session.status != GameStatus.PLAYING:
        return
    s = lobby.session
    alive = s.get_alive_players()
    winner = alive[0] if len(alive) == 1 else None
    s.status = GameStatus.FINISHED
    s.winner_id = winner.player_id if winner else ""
    s.pending_action = None
    s.pending_choice = None
    s.turn_deadline = None
    for p in s.players:
        p.ready = False
    await broadcast_to_lobby(lobby, {"type": "game_end",
                                     "winner_id": winner.player_id if winner else None,
                                     "winner_name": winner.name if winner else None,
                                     "ended_by_admin": True})
    await send_game_state(lobby)
    await broadcast_lobby_list()


async def handle_delete_lobby(conn: Conn, data: dict):
    _login(conn)
    if not _is_admin(conn):
        raise ClientError("Nemáte oprávnění")
    lobby_id = str_field(data, "lobby_id")
    lobby = state.lobbies.get(lobby_id) if lobby_id else None
    if not lobby:
        raise ClientError("Místnost neexistuje")
    bots.release(lobby)
    for pid in lobby.human_ids():
        pinfo = state.player_registry.get(pid)
        if pinfo:
            pinfo["lobby_id"] = None
        await send_to(pid, {"type": "you_were_removed", "message": "Místnost byla smazána administrátorem"})
    del state.lobbies[lobby_id]
    logger.info("Lobby %s deleted by admin %s", lobby_id, conn.player_id)
    await broadcast_lobby_list()


Handler = Callable[[Conn, dict], Awaitable[object]]

HANDLERS: Dict[str, Handler] = {
    "join": handle_join,
    "reconnect": handle_reconnect,
    "logout": handle_logout,
    "list_lobbies": handle_list_lobbies,
    "create_lobby": handle_create_lobby,
    "join_lobby": handle_join_lobby,
    "leave_room": handle_leave_room,
    "set_ready": handle_set_ready,
    "update_settings": handle_update_settings,
    "rename_lobby": handle_rename_lobby,
    "add_bot": handle_add_bot,
    "remove_bot": handle_remove_bot,
    "restart_game": handle_restart_game,
    "play_card": handle_play_card,
    "play_combo": handle_play_combo,
    "draw_card": handle_draw_card,
    "choose": handle_choose,
    "remove_player": handle_remove_player,
    "view_deck": handle_view_deck,
    "end_game": handle_end_game,
    "delete_lobby": handle_delete_lobby,
}
