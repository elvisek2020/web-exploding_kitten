"""Průběh hry: herní logika + rozesílání zpráv + časovače.

Časovače neběží jako samostatné úlohy - `tick()` je volán pravidelně
z pozadí (main.lifespan) a v testech přímo s libovolným `now`."""
import logging
import random
import time
from typing import Any, Dict, Optional

from . import config, game_logic, state
from .game_logic import GameError
from .messaging import (broadcast_lobby_list, broadcast_to_lobby, can_start, public_action,
                        send_game_state, send_room_state, send_to)
from .models import GameStatus, Lobby, Player

logger = logging.getLogger("exploding_kittens")
rng = random.SystemRandom()
MIN_RESUME_SECONDS = 10  # po vyhodnocení akce má hráč na tahu aspoň tolik času


# ---------------------------------------------------------------------------
# Časový limit tahu
# ---------------------------------------------------------------------------
def start_clock(session, now: float) -> None:
    """Nový tah: plný čas podle pravidel místnosti (odpojený hráč jen krátký)."""
    session.turn_paused_remaining = None
    seconds = session.settings.turn_seconds
    deadline = now + seconds if seconds > 0 else None
    current = session.get_player(session.current_player_id)
    if current and not current.connected:
        short = now + config.DISCONNECTED_TURN_SECONDS
        deadline = short if deadline is None else min(deadline, short)
    session.turn_deadline = deadline


def pause_clock(session, now: float) -> None:
    if session.turn_deadline is not None:
        session.turn_paused_remaining = max(0.0, session.turn_deadline - now)
    session.turn_deadline = None


def resume_clock(session, now: float) -> None:
    if session.turn_paused_remaining is None:
        start_clock(session, now)
        return
    session.turn_deadline = now + max(session.turn_paused_remaining, MIN_RESUME_SECONDS)
    session.turn_paused_remaining = None


def on_player_disconnected(session, player_id: str, now: float) -> None:
    """Hráč vypadl ze spojení: jeho tah ani volba nesmí zdržovat ostatní."""
    short = now + config.DISCONNECTED_TURN_SECONDS
    pc = session.pending_choice
    if pc and pc["chooser_id"] == player_id:
        pc["deadline"] = min(pc["deadline"], short)
    if session.current_player_id == player_id:
        if session.turn_deadline is not None or not (session.pending_action or pc):
            session.turn_deadline = min(session.turn_deadline or short, short)
        if session.turn_paused_remaining is not None:
            session.turn_paused_remaining = min(session.turn_paused_remaining,
                                                config.DISCONNECTED_TURN_SECONDS)


# ---------------------------------------------------------------------------
# Konec hry
# ---------------------------------------------------------------------------
async def finish_if_over(lobby: Lobby) -> bool:
    s = lobby.session
    if s.winner_id is not None or s.status == GameStatus.WAITING:
        return s.winner_id is not None
    alive = s.get_alive_players()
    if len(alive) > 1:
        return False
    winner = alive[0] if alive else None
    s.status = GameStatus.FINISHED
    s.winner_id = winner.player_id if winner else ""
    s.pending_action = None
    s.pending_choice = None
    s.turn_deadline = None
    s.turn_paused_remaining = None
    for p in s.players:
        p.ready = False
    await broadcast_to_lobby(lobby, {
        "type": "game_end",
        "winner_id": winner.player_id if winner else None,
        "winner_name": winner.name if winner else None,
    })
    return True


async def _send_private(lobby: Lobby, private: Dict[str, list]) -> None:
    from . import bots  # bots volá game_flow - import až tady kvůli cyklu
    for pid, messages in private.items():
        player = lobby.session.get_player(pid)
        for msg in messages:
            if player and player.is_bot:
                bots.observe(lobby.session, player, msg)
            else:
                await send_to(pid, msg)


def _touch(lobby: Lobby) -> None:
    lobby.last_activity = time.time()


# ---------------------------------------------------------------------------
# Akce hráčů
# ---------------------------------------------------------------------------
async def play_action(lobby: Lobby, player: Optional[Player], card_ids: list,
                      target_id: Optional[str] = None, named_type: Optional[str] = None) -> None:
    s = lobby.session
    now = time.time()
    pa = game_logic.start_action(s, player, card_ids, target_id, named_type,
                                 now, config.NOPE_WINDOW_SECONDS)
    _touch(lobby)
    pause_clock(s, now)
    await broadcast_to_lobby(lobby, {"type": "action_pending", "action": public_action(lobby, pa, now)})
    if config.NOPE_WINDOW_SECONDS <= 0:
        await resolve_pending(lobby, now)
    else:
        await send_game_state(lobby)


async def play_nope(lobby: Lobby, player: Optional[Player], card_id: str) -> None:
    s = lobby.session
    now = time.time()
    result = game_logic.play_nope(s, player, card_id, now, config.NOPE_WINDOW_SECONDS)
    _touch(lobby)
    await broadcast_to_lobby(lobby, {
        "type": "nope_played",
        "player_id": player.player_id,
        "player_name": player.name,
        "cancelled": result["cancelled"],
        "action": public_action(lobby, s.pending_action, now),
    })
    await send_game_state(lobby)


async def resolve_pending(lobby: Lobby, now: Optional[float] = None) -> None:
    s = lobby.session
    now = time.time() if now is None else now
    pa = s.pending_action
    if not pa:
        return
    action = public_action(lobby, pa, now)
    action["seconds_left"] = 0
    out = game_logic.resolve_action(s, now, config.CHOICE_TIMEOUT_SECONDS, rng)
    message: Dict[str, Any] = {"type": "action_resolved", "action": action, **out["public"]}
    transfer = out["public"].get("transfer")
    if transfer:
        message["transfer"] = {**transfer, "from_name": state.player_name(transfer["from_id"]),
                               "to_name": state.player_name(transfer["to_id"])}
    if "next_player_id" in out["public"]:
        message["next_player_name"] = state.player_name(out["public"]["next_player_id"])
    await broadcast_to_lobby(lobby, message)
    await _send_private(lobby, out["private"])

    current = s.get_player(s.current_player_id)
    if current and not current.alive:
        # Hráč odešel, zatímco jeho akce čekala na okno pro Nené
        game_logic.end_turn(s, force=True)
        out["turn_ended"] = True
    if s.pending_choice:
        chooser = s.get_player(s.pending_choice["chooser_id"])
        if chooser and not chooser.connected:
            on_player_disconnected(s, chooser.player_id, now)
    elif out["turn_ended"]:
        start_clock(s, now)
    else:
        resume_clock(s, now)
    await finish_if_over(lobby)
    await send_game_state(lobby)


async def draw(lobby: Lobby, player: Optional[Player], auto: bool = False) -> None:
    s = lobby.session
    now = time.time()
    result = game_logic.draw_card(s, player, now, config.CHOICE_TIMEOUT_SECONDS, rng)
    _touch(lobby)
    if auto:
        await broadcast_to_lobby(lobby, {"type": "auto_draw", "player_id": player.player_id,
                                         "player_name": player.name})
    if result.get("empty"):
        if not auto:
            raise GameError("Balíček je prázdný")
        game_logic.end_turn(s)
        start_clock(s, now)
    elif result.get("exploded"):
        await broadcast_to_lobby(lobby, {"type": "player_died", "player_id": player.player_id,
                                         "player_name": player.name})
        if not await finish_if_over(lobby):
            game_logic.end_turn(s)
            start_clock(s, now)
    elif result.get("defused"):
        await broadcast_to_lobby(lobby, {"type": "exploding_kitten_defused",
                                         "player_id": player.player_id, "player_name": player.name})
        pause_clock(s, now)
        s.turn_paused_remaining = None  # po vrácení koťátka tah končí
        if not player.connected:
            on_player_disconnected(s, player.player_id, now)
    else:
        await send_to(player.player_id, {"type": "card_drawn", "card": result["card"].to_dict(), "auto": auto})
        if not auto:
            # Ostatním jen to, že si lízl (bez karty) - jinak není vidět, co se děje
            await broadcast_to_lobby(lobby, {"type": "player_drew", "player_id": player.player_id,
                                             "player_name": player.name})
        game_logic.end_turn(s)
        start_clock(s, now)
    await finish_if_over(lobby)
    await send_game_state(lobby)


async def choose(lobby: Lobby, player: Optional[Player], data: Optional[dict], auto: bool = False) -> None:
    s = lobby.session
    now = time.time()
    pc = s.pending_choice
    if not pc:
        raise GameError("Teď se nic nevybírá")
    chooser_id = pc["chooser_id"]
    beneficiary_id = pc.get("beneficiary_id")
    if auto:
        out = game_logic.auto_choice(s, rng)
    else:
        out = game_logic.resolve_choice(s, player, data or {}, rng)
    _touch(lobby)

    message: Dict[str, Any] = {
        "type": "choice_resolved", "kind": pc["kind"], "auto": auto,
        "player_id": chooser_id, "player_name": state.player_name(chooser_id),
    }
    if pc["kind"] == "favor":
        message["to_name"] = state.player_name(beneficiary_id)
        message["given"] = bool(out.get("public", {}).get("transfer"))
    if pc["kind"] == "five" and out.get("public", {}).get("card"):
        message["card"] = out["public"]["card"]
    await broadcast_to_lobby(lobby, message)
    await _send_private(lobby, out.get("private", {}))

    if out.get("turn_ended"):
        start_clock(s, now)
    else:
        resume_clock(s, now)
    await finish_if_over(lobby)
    await send_game_state(lobby)


# ---------------------------------------------------------------------------
# Časovače (volá se pravidelně)
# ---------------------------------------------------------------------------
async def tick(now: Optional[float] = None) -> None:
    from . import bots
    now = time.time() if now is None else now
    for lobby in list(state.lobbies.values()):
        s = lobby.session
        if s.status != GameStatus.PLAYING:
            continue
        try:
            if s.pending_action:
                if now >= s.pending_action["deadline"]:
                    await resolve_pending(lobby, now)
            elif s.pending_choice:
                if now >= s.pending_choice["deadline"]:
                    await choose(lobby, None, None, auto=True)
            elif s.turn_deadline is not None and now >= s.turn_deadline:
                current = s.get_player(s.current_player_id)
                if current and current.alive:
                    logger.info("Turn timeout: auto draw for %s in lobby %s", current.name, lobby.lobby_id)
                    await draw(lobby, current, auto=True)
                else:
                    s.turn_deadline = None
            await bots.act(lobby, now)
        except Exception:
            logger.exception("Game tick failed for lobby %s", lobby.lobby_id)


# ---------------------------------------------------------------------------
# Odchod hráče z místnosti / hry
# ---------------------------------------------------------------------------
def remove_member(lobby: Lobby, player_id: str) -> None:
    """Odebere hráče nebo diváka z místnosti a dořeší rozehranou hru.
    Rozeslání stavu je na volajícím (after_membership_change)."""
    if player_id in lobby.spectators:
        lobby.spectators.remove(player_id)
    s = lobby.session
    player = s.get_player(player_id)
    if player:
        if s.status == GameStatus.PLAYING and player.alive:
            now = time.time()
            if s.pending_action and s.pending_action["player_id"] == player_id:
                s.pending_action = None  # karty zůstávají odhozené
            pc = s.pending_choice
            if pc and pc["chooser_id"] == player_id:
                game_logic.auto_choice(s, rng)
            elif pc and pc.get("beneficiary_id") == player_id:
                s.pending_choice = None
            player.alive = False
            s.pending_turns.pop(player_id, None)
            if s.current_player_id == player_id:
                game_logic.end_turn(s, force=True)
                start_clock(s, now)
            elif not (s.pending_action or s.pending_choice) and s.turn_deadline is None:
                resume_clock(s, now)
        s.players = [p for p in s.players if p.player_id != player_id]
    if lobby.owner_id == player_id:
        # Zakladatelem se může stát jen člověk, ne bot
        humans = [p for p in s.players if not p.is_bot]
        lobby.owner_id = humans[0].player_id if humans else ""


async def maybe_start_game(lobby: Lobby) -> bool:
    """Spustí hru, pokud jsou v místnosti 2-5 hráči a všichni jsou připraveni."""
    if not can_start(lobby):
        return False
    game_logic.initialize_game(lobby.session, rng)
    start_clock(lobby.session, time.time())
    logger.info("Game started in lobby %s (%d players)", lobby.lobby_id, len(lobby.session.players))
    await send_game_state(lobby)
    await broadcast_lobby_list()
    return True


async def after_membership_change(lobby: Lobby) -> None:
    if lobby.session.status != GameStatus.WAITING:
        # I při FINISHED: hru mohl ukončit už end_turn (odešel hráč na tahu
        # a zbyl jediný), vítěz se ale ještě neoznámil
        await finish_if_over(lobby)
        await send_game_state(lobby)
    await send_room_state(lobby)
    # Odešel poslední nepřipravený hráč -> zbytek může rovnou hrát
    if not await maybe_start_game(lobby):
        await broadcast_lobby_list()
