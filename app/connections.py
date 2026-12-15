"""Životní cyklus spojení: výpadky, grace period, heartbeat a úklid na pozadí."""
import asyncio
import logging
import time

from . import bots, config, game_flow, state
from .messaging import broadcast_lobby_list, broadcast_to_lobby, send_game_state, send_room_state
from .models import GameStatus

logger = logging.getLogger("exploding_kittens")


async def leave_lobby(player_id: str, reason: str = "left") -> None:
    """Hráč (nebo divák) opouští místnost; prázdná místnost zaniká.
    reason: "left" (odešel sám), "disconnected" (spadlo spojení),
    "timeout" (nevrátil se včas po výpadku), "removed" (odebral ho admin)."""
    lobby = state.get_player_lobby(player_id)
    info = state.player_registry.get(player_id)
    if info:
        info["lobby_id"] = None
        if info.get("is_bot"):
            state.drop_registration(player_id)  # bot mimo místnost neexistuje
    if not lobby:
        return
    player = lobby.session.get_player(player_id)
    game_flow.remove_member(lobby, player_id)
    if not lobby.human_ids():
        # Odešel poslední člověk - boti sami nehrají, místnost zaniká
        bots.release(lobby)
        state.lobbies.pop(lobby.lobby_id, None)
        logger.info("Lobby %s deleted (no humans left)", lobby.lobby_id)
        await broadcast_lobby_list()
        return
    if player and lobby.session.status != GameStatus.WAITING and reason != "removed":
        await broadcast_to_lobby(lobby, {"type": "player_left", "player_id": player_id,
                                         "player_name": player.name, "reason": reason})
    await game_flow.after_membership_change(lobby)


async def force_disconnect_player(pid: str, reason: str = "disconnected") -> None:
    """Úplné odpojení (vypršel heartbeat nebo grace period). Idempotentní."""
    ws = state.connected_clients.pop(pid, None)
    state.player_last_activity.pop(pid, None)
    state.disconnected_at.pop(pid, None)
    try:
        info = state.player_registry.get(pid)
        if info:
            info["disconnected_at"] = time.time()
            logger.info("Disconnect: player=%s (%s) lobby=%s reason=%s",
                        info.get("name", "?"), pid, info.get("lobby_id"), reason)
            await leave_lobby(pid, reason)
    finally:
        if ws:
            try:
                await ws.close(code=config.WS_CLOSE_CONNECTION_LOST)
            except Exception:
                pass


async def handle_connection_lost(pid: str) -> None:
    """Spadlo spojení (reload, pád prohlížeče, výpadek sítě). Hráč zůstává
    v místnosti DISCONNECT_GRACE_SECONDS (ostatní vidí odpočet) a může se
    vrátit; jeho tah ale po krátké době proběhne automaticky. Diváci a hráči
    mimo místnost se odpojí hned."""
    info = state.player_registry.get(pid)
    lobby = state.get_player_lobby(pid)
    player = lobby.session.get_player(pid) if lobby else None
    if not (info and player):
        await force_disconnect_player(pid)
        return

    ws = state.connected_clients.pop(pid, None)
    state.player_last_activity.pop(pid, None)
    now = time.time()
    state.disconnected_at[pid] = now
    info["disconnected_at"] = now
    player.connected = False
    logger.info("Player %s (%s) disconnected from lobby %s, grace period %ds",
                info.get("name", "?"), pid, lobby.lobby_id, config.DISCONNECT_GRACE_SECONDS)
    if ws:
        try:
            await ws.close(code=config.WS_CLOSE_CONNECTION_LOST)
        except Exception:
            pass
    s = lobby.session
    if s.status == GameStatus.PLAYING and player.alive:
        game_flow.on_player_disconnected(s, pid, now)
    await send_room_state(lobby)
    if s.status != GameStatus.WAITING:
        await broadcast_to_lobby(lobby, {"type": "player_disconnected", "player_id": pid,
                                         "player_name": player.name,
                                         "grace_seconds": config.DISCONNECT_GRACE_SECONDS})
        await send_game_state(lobby)


# ---------------------------------------------------------------------------
# Smyčky na pozadí
# ---------------------------------------------------------------------------
async def monitor_heartbeats() -> None:
    while True:
        # Po sekundě, aby odpočet na návrat odpojeného hráče seděl
        await asyncio.sleep(1)
        await process_heartbeats(time.time())


async def process_heartbeats(now: float) -> None:
    """Jeden průchod: mrtvá spojení a vypršené grace period."""
    stale = [pid for pid, last in list(state.player_last_activity.items())
             if now - last > config.WS_HEARTBEAT_TIMEOUT and pid in state.connected_clients]
    for pid in stale:
        logger.info("Heartbeat expired: player=%s", pid)
        try:
            await handle_connection_lost(pid)
        except Exception:
            logger.exception("Error in heartbeat disconnect for %s", pid)
    expired = [pid for pid, t in list(state.disconnected_at.items())
               if now - t > config.DISCONNECT_GRACE_SECONDS]
    for pid in expired:
        if pid in state.connected_clients:
            state.disconnected_at.pop(pid, None)
            continue
        logger.info("Reconnect grace expired: player=%s", pid)
        try:
            await force_disconnect_player(pid, reason="timeout")
        except Exception:
            logger.exception("Error in grace-expiry disconnect for %s", pid)


async def cleanup_lobbies() -> None:
    while True:
        await asyncio.sleep(30)
        now = time.time()
        to_delete = [lid for lid, lobby in list(state.lobbies.items())
                     if (not lobby.human_ids() and now - lobby.created_at > 60)
                     or now - lobby.last_activity > config.LOBBY_INACTIVITY_TIMEOUT]
        for lid in to_delete:
            lobby = state.lobbies.pop(lid, None)
            if not lobby:
                continue
            bots.release(lobby)
            for pid in lobby.human_ids():
                info = state.player_registry.get(pid)
                if info:
                    info["lobby_id"] = None
                ws = state.connected_clients.get(pid)
                if ws:
                    try:
                        await ws.send_json({"type": "you_were_removed",
                                            "message": "Místnost byla ukončena z důvodu neaktivity"})
                    except Exception:
                        pass
            logger.info("Removed lobby %s (empty or inactive)", lid)
        if to_delete:
            await broadcast_lobby_list()


async def periodic_cleanup() -> None:
    from .security import admin_locked_out
    while True:
        await asyncio.sleep(60)
        state.rate_limiter.cleanup()
        for ip in [ip for ip, cnt in state.ip_connections.items() if cnt <= 0]:
            del state.ip_connections[ip]
        for ip in list(state.admin_failures.keys()):
            admin_locked_out(ip)  # zároveň uklidí prošlé záznamy
        now = time.time()
        stale = [pid for pid, info in list(state.player_registry.items())
                 if pid not in state.connected_clients and not info.get("lobby_id")
                 and (_token_expired(info) or now - info.get("disconnected_at", now) > config.REGISTRY_DISCONNECT_TTL)]
        for pid in stale:
            token = state.player_registry.pop(pid, {}).get("token")
            if token:
                state.token_map.pop(token, None)


async def game_ticker() -> None:
    while True:
        await asyncio.sleep(config.GAME_TICK_SECONDS)
        await game_flow.tick()


def _token_expired(info: dict) -> bool:
    """Token platí TOKEN_EXPIRY_SECONDS od poslední aktivity (klouzavě),
    takže nevyprší uprostřed dlouhé hry."""
    if config.TOKEN_EXPIRY_SECONDS <= 0:
        return False
    last = max(info.get("token_created_at", 0), info.get("last_seen", 0))
    return (time.time() - last) > config.TOKEN_EXPIRY_SECONDS


token_expired = _token_expired
