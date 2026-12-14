"""Životní cyklus spojení: výpadky, grace period, heartbeat a úklid na pozadí."""
import asyncio
import logging
import time

from . import config, game_flow, state
from .messaging import broadcast_lobby_list, send_game_state
from .models import GameStatus

logger = logging.getLogger("exploding_kittens")


async def leave_lobby(player_id: str) -> None:
    """Hráč (nebo divák) opouští místnost; prázdná místnost zaniká."""
    lobby = state.get_player_lobby(player_id)
    info = state.player_registry.get(player_id)
    if info:
        info["lobby_id"] = None
    if not lobby:
        return
    game_flow.remove_member(lobby, player_id)
    if not lobby.session.players and not lobby.spectators:
        state.lobbies.pop(lobby.lobby_id, None)
        logger.info("Lobby %s deleted (empty)", lobby.lobby_id)
        await broadcast_lobby_list()
    else:
        await game_flow.after_membership_change(lobby)


async def force_disconnect_player(pid: str) -> None:
    """Úplné odpojení (vypršel heartbeat nebo grace period). Idempotentní."""
    ws = state.connected_clients.pop(pid, None)
    state.player_last_activity.pop(pid, None)
    state.disconnected_at.pop(pid, None)
    info = state.player_registry.get(pid)
    if info:
        info["disconnected_at"] = time.time()
        logger.info("Disconnect: player=%s (%s) lobby=%s", info.get("name", "?"), pid, info.get("lobby_id"))
        await leave_lobby(pid)
    if ws:
        try:
            await ws.close(code=4000)
        except Exception:
            pass


async def handle_connection_lost(pid: str) -> None:
    """Spadlo spojení. Hráč v běžící hře zůstává DISCONNECT_GRACE_SECONDS ve hře
    (může se vrátit), jeho tah ale po krátké době proběhne automaticky."""
    info = state.player_registry.get(pid)
    lobby = state.get_player_lobby(pid)
    player = lobby.session.get_player(pid) if lobby else None
    if info and player and lobby.session.status == GameStatus.PLAYING and player.alive:
        ws = state.connected_clients.pop(pid, None)
        state.player_last_activity.pop(pid, None)
        now = time.time()
        state.disconnected_at[pid] = now
        info["disconnected_at"] = now
        player.connected = False
        game_flow.on_player_disconnected(lobby.session, pid, now)
        logger.info("Player %s (%s) disconnected during game, grace period %ds",
                    info.get("name", "?"), pid, config.DISCONNECT_GRACE_SECONDS)
        if ws:
            try:
                await ws.close(code=4000)
            except Exception:
                pass
        await send_game_state(lobby)
    else:
        await force_disconnect_player(pid)


# ---------------------------------------------------------------------------
# Smyčky na pozadí
# ---------------------------------------------------------------------------
async def monitor_heartbeats() -> None:
    while True:
        await asyncio.sleep(10)
        now = time.time()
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
                await force_disconnect_player(pid)
            except Exception:
                logger.exception("Error in grace-expiry disconnect for %s", pid)


async def cleanup_lobbies() -> None:
    while True:
        await asyncio.sleep(30)
        now = time.time()
        to_delete = [lid for lid, lobby in list(state.lobbies.items())
                     if (not lobby.member_ids() and now - lobby.created_at > 60)
                     or now - lobby.last_activity > config.LOBBY_INACTIVITY_TIMEOUT]
        for lid in to_delete:
            lobby = state.lobbies.pop(lid, None)
            if not lobby:
                continue
            for pid in lobby.member_ids():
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
    if config.TOKEN_EXPIRY_SECONDS <= 0:
        return False
    return (time.time() - info.get("token_created_at", 0)) > config.TOKEN_EXPIRY_SECONDS


token_expired = _token_expired
