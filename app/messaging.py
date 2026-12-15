"""Odesílání zpráv klientům a skládání stavu místnosti / hry."""
import json
import logging
import math
import time
from typing import Any, Dict, Optional

from . import config, state
from .game_logic import choice_options, kittens_in_deck
from .models import GameStatus, Lobby

logger = logging.getLogger("exploding_kittens")


async def send_to(player_id: str, message: dict) -> None:
    ws = state.connected_clients.get(player_id)
    if not ws:
        return
    try:
        await ws.send_json(message)
    except Exception:
        logger.debug("send_to %s failed", player_id)


async def broadcast_to_lobby(lobby: Lobby, message: dict,
                             overrides: Optional[Dict[str, dict]] = None) -> None:
    """Pošle zprávu hráčům i divákům v místnosti.

    overrides: player_id -> jiná (typicky podrobnější) verze zprávy jen pro
    daného hráče; ostatní dostanou `message`."""
    # Neserializovatelná zpráva je chyba programu - nesmí se tiše zahodit
    try:
        payload = json.dumps(message)
        override_payloads = {pid: json.dumps(m) for pid, m in (overrides or {}).items()}
    except (TypeError, ValueError):
        logger.exception("broadcast_to_lobby: message is not JSON serializable (type=%s)", message.get("type"))
        return

    for pid in lobby.member_ids():
        ws = state.connected_clients.get(pid)
        if not ws:
            continue
        try:
            await ws.send_text(override_payloads.get(pid, payload))
        except Exception as e:
            # Spojení nevyhazovat - uklidí ho jeho vlastní smyčka (jinak by
            # z hráče zůstal "duch" bez spojení, ale bez grace period)
            logger.warning("broadcast_to_lobby: send to %s failed: %s", pid, e)


def build_lobby_list() -> list:
    return [{
        "lobby_id": lid,
        "name": lobby.name,
        "player_count": len(lobby.session.players),
        "max_players": config.MAX_PLAYERS_PER_LOBBY,
        "spectator_count": len(lobby.spectators),
        "status": lobby.session.status.value,
    } for lid, lobby in state.lobbies.items()]


async def send_lobby_list_to(player_id: str) -> None:
    await send_to(player_id, {"type": "lobby_list", "lobbies": build_lobby_list()})


async def broadcast_lobby_list() -> None:
    """Seznam místností všem, kdo právě nejsou v žádné místnosti."""
    for pid, info in list(state.player_registry.items()):
        if not info.get("lobby_id") and pid in state.connected_clients:
            await send_lobby_list_to(pid)


def can_start(lobby: Lobby) -> bool:
    players = lobby.session.players
    return (lobby.session.status == GameStatus.WAITING
            and 2 <= len(players) <= config.MAX_PLAYERS_PER_LOBBY
            and any(not p.is_bot for p in players)
            and all(p.ready for p in players))


def player_view(viewer_id: Optional[str], p, now: float, hide_hand: bool = True) -> dict:
    """Hráč tak, jak ho vidí `viewer_id`: ruka jen vlastní, admin příznak jen
    sám sobě (nebo adminovi), odpočet návratu u odpojeného hráče."""
    d = p.to_dict(hide_hand=hide_hand,
                  reveal_admin=viewer_id == p.player_id or state.is_admin(viewer_id))
    if p.player_id in state.disconnected_at:
        left = state.disconnected_at[p.player_id] + config.DISCONNECT_GRACE_SECONDS - now
        d["reconnect_seconds_left"] = max(0, math.ceil(left))
    return d


def room_state(lobby: Lobby, viewer_id: Optional[str] = None, now: Optional[float] = None) -> dict:
    now = time.time() if now is None else now
    return {
        "type": "lobby_state",
        "lobby_id": lobby.lobby_id,
        "lobby_name": lobby.name,
        "status": lobby.session.status.value,
        "owner_id": lobby.owner_id,
        "settings": lobby.session.settings.to_dict(),
        "players": [player_view(viewer_id, p, now) for p in lobby.session.players],
        "max_players": config.MAX_PLAYERS_PER_LOBBY,
        "spectators": [{"player_id": pid, "name": state.player_name(pid)} for pid in lobby.spectators],
        "can_start": can_start(lobby),
    }


async def send_room_state(lobby: Lobby, target_player_id: Optional[str] = None) -> None:
    now = time.time()
    targets = [target_player_id] if target_player_id else lobby.member_ids()
    for pid in targets:
        if pid in state.connected_clients:
            await send_to(pid, room_state(lobby, pid, now))


def _seconds_left(deadline: Optional[float], now: float) -> Optional[float]:
    return None if deadline is None else round(max(0.0, deadline - now), 2)


def public_action(lobby: Lobby, pa: Optional[dict], now: Optional[float] = None) -> Optional[dict]:
    """Čekající akce tak, jak ji smí vidět všichni (bez ID karet)."""
    if not pa:
        return None
    now = time.time() if now is None else now
    return {
        "id": pa["id"],
        "player_id": pa["player_id"],
        "player_name": state.player_name(pa["player_id"]),
        "kind": pa["kind"],
        "card_type": pa["card_type"],
        "card_types": pa["card_types"],
        "target_id": pa.get("target_id"),
        "target_name": state.player_name(pa["target_id"]) if pa.get("target_id") else None,
        "named_type": pa.get("named_type"),
        "nopes": pa["nopes"],
        "cancelled": pa["nopes"] % 2 == 1,
        "seconds_left": _seconds_left(pa.get("deadline"), now),
    }


def game_state_for(lobby: Lobby, viewer_id: str, now: float) -> dict:
    s = lobby.session
    is_player = s.get_player(viewer_id) is not None
    pc = s.pending_choice
    choice = None
    if pc:
        choice = {
            "kind": pc["kind"],
            "chooser_id": pc["chooser_id"],
            "chooser_name": state.player_name(pc["chooser_id"]),
            "seconds_left": _seconds_left(pc.get("deadline"), now),
        }
        if pc["kind"] == "favor":
            choice["beneficiary_id"] = pc["beneficiary_id"]
            choice["beneficiary_name"] = state.player_name(pc["beneficiary_id"])
        if pc["chooser_id"] == viewer_id:
            choice["options"] = choice_options(s)

    if s.pending_action or s.pending_choice:
        turn_left = s.turn_paused_remaining
    else:
        turn_left = _seconds_left(s.turn_deadline, now)

    return {
        "type": "game_state",
        "lobby_id": lobby.lobby_id,
        "lobby_name": lobby.name,
        "status": s.status.value,
        "owner_id": lobby.owner_id,
        "settings": s.settings.to_dict(),
        "current_player_id": s.current_player_id,
        "pending_turns": dict(s.pending_turns),
        "draw_pile_size": len(s.draw_pile),
        "discard_pile_size": len(s.discard_pile),
        "discard_top": s.discard_pile[-1].to_dict() if s.discard_pile else None,
        # Kolik koťátek v balíčku zbývá je veřejná informace (vědí se počty i výbuchy)
        "kittens_in_deck": kittens_in_deck(s),
        "reverse_direction": s.reverse_direction,
        "pending_action": public_action(lobby, s.pending_action, now),
        "pending_choice": choice,
        "turn_seconds_left": turn_left,
        "turn_paused": bool(s.pending_action or s.pending_choice),
        "winner_id": s.winner_id,
        "players": [player_view(viewer_id, p, now, hide_hand=p.player_id != viewer_id) for p in s.players],
        "spectators": [{"player_id": pid, "name": state.player_name(pid)} for pid in lobby.spectators],
        "you_are_spectator": not is_player,
    }


async def send_game_state(lobby: Lobby) -> None:
    now = time.time()
    for pid in lobby.member_ids():
        if pid in state.connected_clients:
            await send_to(pid, game_state_for(lobby, pid, now))
