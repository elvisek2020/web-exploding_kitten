"""Pomocné funkce pro WebSocket testy."""
import time
from contextlib import ExitStack
from typing import List, Optional, Tuple

from app import game_flow, state
from app.game_logic import create_card
from app.models import CardType

ADMIN_PASSWORD = "test-admin-heslo"


def recv_until(ws, msg_type: str, limit: int = 40) -> dict:
    """Čte zprávy, dokud nepřijde požadovaný typ (ostatní přeskočí)."""
    seen = []
    for _ in range(limit):
        msg = ws.receive_json()
        if msg.get("type") == msg_type:
            return msg
        seen.append(msg.get("type"))
    raise AssertionError(f"Zpráva {msg_type!r} nepřišla, přišly: {seen}")


def drop_connection(ws_cm, ws, observer, until: str) -> dict:
    """Simuluje výpadek spojení hráče `ws` a vrátí zprávy, které mezitím přišly
    hráči `observer` (podle typu), včetně zprávy `until`.

    Samotné `ws_cm.__exit__()` pošle odpojení a hned zruší úlohu serveru, takže
    obsluha odpojení se nemusí stihnout dokončit a test pak náhodně padá. Proto
    nejdřív jen odpojit, počkat na poslední zprávu obsluhy odpojení (`game_state`
    během hry, `lobby_state` v čekárně) a teprve pak testovací spojení zavřít."""
    ws.close(1000)
    received = {}
    for _ in range(40):
        msg = observer.receive_json()
        received[msg.get("type")] = msg
        if msg.get("type") == until:
            break
    else:
        raise AssertionError(f"Zpráva {until!r} nepřišla, přišly: {list(received)}")
    ws_cm.__exit__(None, None, None)
    return received


def join(ws, name, password: Optional[str] = None) -> dict:
    msg = {"type": "join", "name": name}
    if password is not None:
        msg["password"] = password
    ws.send_json(msg)
    return ws.receive_json()


def join_ok(ws, name, password: Optional[str] = None) -> dict:
    resp = join(ws, name, password)
    assert resp["type"] == "join_ok", resp
    assert ws.receive_json()["type"] == "lobby_list"
    return resp


def assert_alive(ws) -> None:
    """Spojení pořád funguje (server po chybě nespadl)."""
    ws.send_json({"type": "ping"})
    assert recv_until(ws, "pong")["type"] == "pong"


def open_players(client, stack: ExitStack, names: List[str],
                 admin: Optional[str] = None) -> List[Tuple[object, str]]:
    players = []
    for name in names:
        ws = stack.enter_context(client.websocket_connect("/ws"))
        resp = join_ok(ws, name, ADMIN_PASSWORD if name == admin else None)
        players.append((ws, resp["player_id"]))
    return players


def create_room(players, name: str = "Testovací místnost") -> str:
    """První hráč založí místnost, ostatní se připojí. Vrací lobby_id."""
    first_ws, _ = players[0]
    first_ws.send_json({"type": "create_lobby", "name": name})
    lobby_id = recv_until(first_ws, "lobby_joined")["lobby_id"]
    for ws, _ in players[1:]:
        ws.send_json({"type": "join_lobby", "lobby_id": lobby_id})
        recv_until(ws, "lobby_joined")
    for ws, _ in players:
        # stav místnosti po připojení posledního hráče
        room = recv_until(ws, "lobby_state")
        while len(room["players"]) < len(players):
            room = recv_until(ws, "lobby_state")
    return lobby_id


def start_game(client, stack: ExitStack, names: List[str], admin: Optional[str] = None):
    """Přihlásí hráče, založí místnost a odstartuje hru. Vrací (hráči, lobby_id)."""
    players = open_players(client, stack, names, admin)
    lobby_id = create_room(players)
    for ws, _ in players:
        ws.send_json({"type": "set_ready", "ready": True})
    for ws, _ in players:
        game = recv_until(ws, "game_state")
        assert game["status"] == "playing"
    return players, lobby_id


def session_of(lobby_id: str):
    return state.lobbies[lobby_id].session


def rig_turn(session, player_id: str, hand: list) -> None:
    """Deterministický stav: hráč je na tahu a má zadané karty."""
    session.current_player_id = player_id
    session.pending_turns = {player_id: 1}
    session.pending_action = None
    session.pending_choice = None
    session.turn_deadline = None
    session.turn_paused_remaining = None
    session.get_player(player_id).hand = list(hand)


def run_timers(client, seconds_ahead: float = 1000.0) -> None:
    """Posune herní časovače (okno pro Nené, volby, limit tahu) o daný čas."""
    client.portal.call(game_flow.tick, time.time() + seconds_ahead)


def bot_step(client) -> None:
    """Jeden krok botů: časovač se posune daleko za dobu jejich "přemýšlení"
    (první volání bota naplánuje, druhé ho nechá zahrát)."""
    run_timers(client, 100_000)
    run_timers(client, 200_000)


def card(card_type: CardType, card_id: str):
    return create_card(card_type, card_id)
