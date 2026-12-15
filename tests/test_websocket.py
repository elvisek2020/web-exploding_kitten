"""Integrační testy HTTP a WebSocket API (přihlášení, místnosti, průběh hry)."""
import time
from contextlib import ExitStack

import pytest
from starlette.websockets import WebSocketDisconnect

from app import config, connections, game_flow, main, state
from app.models import CardType
from tests.helpers import (
    assert_alive, card, create_room, drop_connection, join, join_ok, open_players,
    recv_until, rig_turn, run_timers, session_of, start_game,
)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_index_has_cache_busting_version(client, monkeypatch):
    html = client.get("/").text
    assert "{{APP_VERSION}}" not in html
    assert f"/static/app.js?v={main.APP_VERSION}" in html
    assert f"/static/style.css?v={main.APP_VERSION}" in html


def test_super_power_page(client):
    html = client.get("/super_power").text
    assert "/static/super_power.js?v=" in html
    assert "{{APP_VERSION}}" not in html


def test_static_files_served(client):
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/version.json").json()["version"]


# ---------------------------------------------------------------------------
# Přihlášení a místnosti
# ---------------------------------------------------------------------------
def test_join_returns_token_and_lobby_list(client):
    with client.websocket_connect("/ws") as ws:
        resp = join(ws, "Alice")
        assert resp["type"] == "join_ok"
        assert resp["is_super_power"] is False
        assert len(resp["token"]) >= 40
        assert ws.receive_json() == {"type": "lobby_list", "lobbies": []}


def test_duplicate_name_is_rejected_case_insensitive(client):
    with ExitStack() as stack:
        open_players(client, stack, ["Alice"])
        ws = stack.enter_context(client.websocket_connect("/ws"))
        assert join(ws, "alice")["message"] == "Jméno je již obsazené"


def test_second_join_on_same_connection_is_rejected(client):
    with client.websocket_connect("/ws") as ws:
        join_ok(ws, "Alice")
        assert join(ws, "Bob")["message"] == "Již jste přihlášeni"


def test_create_and_join_lobby(client):
    with ExitStack() as stack:
        players = open_players(client, stack, ["Alice", "Bob"])
        lobby_id = create_room(players, "Kočičí doupě")
        lobby = state.lobbies[lobby_id]
        assert lobby.name == "Kočičí doupě"
        assert [p.name for p in lobby.session.players] == ["Alice", "Bob"]


def test_join_running_game_is_rejected(client):
    with ExitStack() as stack:
        _, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (late_ws, _), = open_players(client, stack, ["Pozdní"])
        late_ws.send_json({"type": "join_lobby", "lobby_id": lobby_id})
        assert recv_until(late_ws, "error")["message"] == "V této místnosti již probíhá hra"


def test_leave_room_removes_empty_lobby(client):
    with ExitStack() as stack:
        players = open_players(client, stack, ["Alice"])
        lobby_id = create_room(players)
        ws, _ = players[0]
        ws.send_json({"type": "leave_room"})
        recv_until(ws, "lobby_left")
        assert lobby_id not in state.lobbies


def test_logout_frees_name(client):
    with client.websocket_connect("/ws") as ws:
        join_ok(ws, "Alice")
        ws.send_json({"type": "logout"})
        assert recv_until(ws, "leave_ok")
    with client.websocket_connect("/ws") as ws:
        join_ok(ws, "Alice")


def test_reconnect_with_token(client):
    with client.websocket_connect("/ws") as ws:
        token = join_ok(ws, "Alice")["token"]
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "reconnect", "token": token})
        assert recv_until(ws, "reconnect_ok")["is_super_power"] is False


def test_reconnect_with_invalid_token(client):
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "reconnect", "token": "nesmysl"})
        assert recv_until(ws, "error")["message"] == "Neplatný token"


def test_reconnect_with_expired_token(client, monkeypatch):
    monkeypatch.setattr(config, "TOKEN_EXPIRY_SECONDS", 10)
    with client.websocket_connect("/ws") as ws:
        resp = join_ok(ws, "Alice")
    info = state.player_registry[resp["player_id"]]
    info["token_created_at"] -= 60
    info["last_seen"] -= 60
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "reconnect", "token": resp["token"]})
        error = recv_until(ws, "error")
        assert error["message"] == "Token vypršel, přihlaš se znovu"
        assert error["code"] == "token_expired"


def test_reconnect_returns_player_to_running_game(client):
    """Výpadek spojení během hry: hráč zůstává ve hře (grace period) a vrátí se."""
    with ExitStack() as stack:
        players = open_players(client, stack, ["Alice"])
        bob_cm = client.websocket_connect("/ws")
        bob = bob_cm.__enter__()
        bob_resp = join_ok(bob, "Bob")
        lobby_id = create_room(players + [(bob, bob_resp["player_id"])])
        for ws in (players[0][0], bob):
            ws.send_json({"type": "set_ready", "ready": True})
        for ws in (players[0][0], bob):
            recv_until(ws, "game_state")

        alice = players[0][0]
        state = drop_connection(bob_cm, bob, alice, "game_state")["game_state"]  # Bobovi spadne spojení
        bob_state = next(p for p in state["players"] if p["name"] == "Bob")
        assert bob_state["connected"] is False and bob_state["alive"] is True

        bob = stack.enter_context(client.websocket_connect("/ws"))
        bob.send_json({"type": "reconnect", "token": bob_resp["token"]})
        recv_until(bob, "reconnect_ok")
        assert recv_until(bob, "lobby_joined")["lobby_id"] == lobby_id
        state = recv_until(bob, "game_state")
        me = next(p for p in state["players"] if p["name"] == "Bob")
        assert me["connected"] is True and "hand" in me


# ---------------------------------------------------------------------------
# Průběh hry
# ---------------------------------------------------------------------------
def test_game_starts_when_all_ready(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob", "Cyril"])
        session = session_of(lobby_id)
        assert len(session.players) == 3
        assert all(len(p.hand) == 8 for p in session.players)


def test_game_state_hides_other_hands(client):
    with ExitStack() as stack:
        (alice, alice_id), (bob, bob_id) = open_players(client, stack, ["Alice", "Bob"])
        create_room([(alice, alice_id), (bob, bob_id)])
        alice.send_json({"type": "set_ready", "ready": True})
        bob.send_json({"type": "set_ready", "ready": True})
        state = recv_until(bob, "game_state")
        for p in state["players"]:
            if p["player_id"] == bob_id:
                assert len(p["hand"]) == 8
            else:
                assert "hand" not in p
        assert "draw_pile" not in state


def test_draw_card_and_turn_passes(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, alice_id), (bob, bob_id) = players
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [])
        session.draw_pile = [card(CardType.SKIP, "x1"), card(CardType.SKIP, "x2")]
        alice.send_json({"type": "draw_card"})
        assert recv_until(alice, "card_drawn")["card"]["id"] == "x1"
        assert recv_until(alice, "game_state")["current_player_id"] == bob_id


def test_cannot_play_or_draw_out_of_turn(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, alice_id), (bob, bob_id) = players
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [])
        session.get_player(bob_id).hand = [card(CardType.SKIP, "bob-skip")]
        bob.send_json({"type": "play_card", "card_id": "bob-skip"})
        assert recv_until(bob, "error")["message"] == "Není váš tah"
        bob.send_json({"type": "draw_card"})
        assert recv_until(bob, "error")["message"] == "Není váš tah"
        assert [c.id for c in session.get_player(bob_id).hand] == ["bob-skip"]


def test_cannot_play_card_of_another_player(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, alice_id), (bob, bob_id) = players
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [card(CardType.SKIP, "a-skip")])
        session.get_player(bob_id).hand = [card(CardType.ATTACK, "bob-attack")]
        alice.send_json({"type": "play_card", "card_id": "bob-attack"})
        assert recv_until(alice, "error")["message"] == "Karta není v ruce"


def test_nope_out_of_turn_cancels_skip(client, monkeypatch):
    monkeypatch.setattr(config, "NOPE_WINDOW_SECONDS", 30)
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, alice_id), (bob, bob_id) = players
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [card(CardType.SKIP, "a-skip")])
        session.get_player(bob_id).hand = [card(CardType.NOPE, "b-nope")]
        alice.send_json({"type": "play_card", "card_id": "a-skip"})
        pending = recv_until(bob, "action_pending")["action"]
        assert pending["card_type"] == "SKIP" and pending["seconds_left"] > 25
        assert recv_until(bob, "game_state")["current_player_id"] == alice_id
        bob.send_json({"type": "play_card", "card_id": "b-nope"})
        assert recv_until(bob, "nope_played")["cancelled"] is True
        run_timers(client)
        resolved = recv_until(bob, "action_resolved")
        assert resolved["cancelled"] is True
        assert recv_until(bob, "game_state")["current_player_id"] == alice_id


def test_exploding_kitten_without_defuse_ends_game(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, alice_id), (bob, bob_id) = players
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [])
        session.draw_pile = [card(CardType.EXPLODING_KITTEN, "ek")]
        alice.send_json({"type": "draw_card"})
        assert recv_until(bob, "player_died")["player_id"] == alice_id
        assert recv_until(bob, "game_end")["winner_id"] == bob_id
        assert session.status.value == "finished"


def test_restart_only_after_game_end(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        alice, _ = players[0]
        alice.send_json({"type": "restart_game"})
        assert recv_until(alice, "error")["message"] == "Novou hru lze začít až po skončení té současné"
        assert session_of(lobby_id).status.value == "playing"


def test_end_turn_message_no_longer_exists(client):
    """Dřívější cheat: ukončení tahu bez líznutí karty."""
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, alice_id), _ = players
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [])
        alice.send_json({"type": "end_turn"})
        assert recv_until(alice, "error")["message"] == "Neznámý typ zprávy"
        assert session.current_player_id == alice_id
        assert_alive(alice)


# ---------------------------------------------------------------------------
# Název aplikace, chybové stránky
# ---------------------------------------------------------------------------
def test_pages_use_app_name(client):
    assert f"<title>{config.APP_NAME}</title>" in client.get("/").text
    assert f"<title>Super Power — {config.APP_NAME}</title>" in client.get("/super_power").text


def test_app_name_is_escaped(monkeypatch):
    monkeypatch.setattr(config, "APP_NAME", "<script>Kočky</script>")
    page = main._render_page()
    assert "<script>Kočky" not in page
    assert "&lt;script&gt;Kočky" in page


def test_head_requests_for_monitoring(client):
    for path in ("/", "/health"):
        assert client.head(path).status_code == 200


def test_404_page_in_czech_for_browser(client):
    resp = client.get("/neexistuje", headers={"accept": "text/html"})
    assert resp.status_code == 404
    assert "Stránka nenalezena" in resp.text
    assert 'href="/"' in resp.text


def test_404_plain_text_for_other_clients(client):
    resp = client.get("/neexistuje")
    assert resp.status_code == 404
    assert resp.text == "404 Stránka nenalezena"


def test_restart_clears_previous_hands(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, alice_id), (bob, bob_id) = players
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [])
        session.draw_pile = [card(CardType.EXPLODING_KITTEN, "ek")]
        alice.send_json({"type": "draw_card"})
        recv_until(bob, "game_end")
        bob.send_json({"type": "restart_game"})
        state = recv_until(bob, "lobby_state")
        assert state["status"] == "waiting"
        assert all(p["hand_size"] == 0 and p["alive"] for p in state["players"])


def test_turn_timer_draws_automatically(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, alice_id), (bob, bob_id) = players
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [])
        session.draw_pile = [card(CardType.SKIP, "x1"), card(CardType.SKIP, "x2")]
        session.turn_deadline = time.time() + 60
        run_timers(client, 30)
        assert session.current_player_id == alice_id, "limit ještě nevypršel"
        run_timers(client, 61)
        assert recv_until(bob, "auto_draw")["player_id"] == alice_id
        assert recv_until(alice, "card_drawn")["auto"] is True
        assert session.current_player_id == bob_id


def test_disconnected_player_on_turn_does_not_block_game(client):
    with ExitStack() as stack:
        players = open_players(client, stack, ["Alice"])
        bob_cm = client.websocket_connect("/ws")
        bob = bob_cm.__enter__()
        bob_id = join_ok(bob, "Bob")["player_id"]
        lobby_id = create_room(players + [(bob, bob_id)])
        for ws in (players[0][0], bob):
            ws.send_json({"type": "set_ready", "ready": True})
        for ws in (players[0][0], bob):
            recv_until(ws, "game_state")
        session = session_of(lobby_id)
        rig_turn(session, bob_id, [])
        session.draw_pile = [card(CardType.SKIP, f"x{i}") for i in range(3)]
        state = drop_connection(bob_cm, bob, players[0][0], "game_state")["game_state"]
        assert state["turn_seconds_left"] <= config.DISCONNECTED_TURN_SECONDS
        run_timers(client, config.DISCONNECTED_TURN_SECONDS + 1)
        assert recv_until(players[0][0], "auto_draw")["player_name"] == "Bob"
        assert session.current_player_id == players[0][1]


def test_defuse_position_choice_over_websocket(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, alice_id), (bob, _) = players
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [card(CardType.DEFUSE, "def")])
        session.draw_pile = [card(CardType.EXPLODING_KITTEN, "ek")] + [card(CardType.SKIP, f"x{i}") for i in range(4)]
        alice.send_json({"type": "draw_card"})
        recv_until(bob, "exploding_kitten_defused")
        mine = recv_until(alice, "game_state")
        assert mine["pending_choice"]["kind"] == "defuse"
        assert mine["pending_choice"]["options"] == {"max_position": 4}
        theirs = recv_until(bob, "game_state")
        assert "options" not in theirs["pending_choice"]
        bob.send_json({"type": "choose", "position": 0})
        assert recv_until(bob, "error")["message"] == "Teď vybírá jiný hráč"
        alice.send_json({"type": "choose", "position": 4})
        assert recv_until(alice, "kitten_placed")["position"] == 4
        public = recv_until(bob, "choice_resolved")
        assert public["kind"] == "defuse" and "position" not in public
        assert session.draw_pile[4].id == "ek"


def test_combo_pair_steals_card(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, alice_id), (bob, bob_id) = players
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [card(CardType.CAT_MICKA, "m1"), card(CardType.CAT_MICKA, "m2")])
        session.get_player(bob_id).hand = [card(CardType.DEFUSE, "bob-def")]
        alice.send_json({"type": "play_combo", "card_ids": ["m1", "m2"], "target_player_id": bob_id})
        assert recv_until(alice, "card_received")["card"]["id"] == "bob-def"
        assert recv_until(bob, "card_lost")["card"]["id"] == "bob-def"
        assert [c.id for c in session.get_player(alice_id).hand] == ["bob-def"]


def test_room_settings_only_owner_and_only_before_game(client):
    with ExitStack() as stack:
        (alice, _), (bob, _) = players = open_players(client, stack, ["Alice", "Bob"])
        lobby_id = create_room(players)
        bob.send_json({"type": "update_settings", "settings": {"attack_mode": "classic"}})
        assert "zakladatel" in recv_until(bob, "error")["message"]
        alice.send_json({"type": "update_settings", "settings": {
            "attack_mode": "official", "turn_seconds": 90, "cat_cards": False,
            "include_reverse": "ano", "hard_mode": True}})
        room = recv_until(alice, "lobby_state")
        assert room["settings"] == {"attack_mode": "official", "include_reverse": True,
                                    "cat_cards": False, "hard_mode": True, "turn_seconds": 90}
        for ws in (alice, bob):
            ws.send_json({"type": "set_ready", "ready": True})
        recv_until(alice, "game_state")
        alice.send_json({"type": "update_settings", "settings": {"turn_seconds": 30}})
        assert "během hry" in recv_until(alice, "error")["message"]
        assert session_of(lobby_id).settings.turn_seconds == 90


def test_owner_renames_room_and_everyone_sees_it(client):
    with ExitStack() as stack:
        (alice, _), (bob, _), (cyril, _) = open_players(client, stack, ["Alice", "Bob", "Cyril"])
        lobby_id = create_room([(alice, None), (bob, None)])
        bob.send_json({"type": "rename_lobby", "name": "Bobova"})
        assert "zakladatel" in recv_until(bob, "error")["message"]
        for bad in ("", "   ", None, 42):
            alice.send_json({"type": "rename_lobby", "name": bad})
            assert "název" in recv_until(alice, "error")["message"]
        alice.send_json({"type": "rename_lobby", "name": "  Páteční\u200b   partie u Alice a Boba  "})
        room = recv_until(bob, "lobby_state")
        while room["lobby_name"] == "Testovací místnost":
            room = recv_until(bob, "lobby_state")
        # Bílé znaky sjednocené, neviditelné znaky pryč, délka oříznutá
        assert room["lobby_name"] == "Páteční partie u Alice"[:config.MAX_LOBBY_NAME_LENGTH]
        assert state.lobbies[lobby_id].name == room["lobby_name"]
        # Hráč, který si prohlíží seznam místností, vidí nový název
        listing = recv_until(cyril, "lobby_list")
        while [lobby["name"] for lobby in listing["lobbies"]] != [room["lobby_name"]]:
            listing = recv_until(cyril, "lobby_list")


def test_spectator_joins_running_game_and_sees_no_hands(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (viewer, viewer_id), = open_players(client, stack, ["Divák"])
        viewer.send_json({"type": "join_lobby", "lobby_id": lobby_id, "spectate": True})
        assert recv_until(viewer, "lobby_joined")["spectator"] is True
        game = recv_until(viewer, "game_state")
        assert game["you_are_spectator"] is True
        assert all("hand" not in p for p in game["players"])
        viewer.send_json({"type": "draw_card"})
        assert recv_until(viewer, "error")["message"] == "Sleduješ hru, nehraješ"
        assert viewer_id in state.lobbies[lobby_id].spectators


def test_spectator_takes_seat_after_restart(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, alice_id), (bob, _) = players
        (viewer, viewer_id), = open_players(client, stack, ["Divák"])
        viewer.send_json({"type": "join_lobby", "lobby_id": lobby_id, "spectate": True})
        recv_until(viewer, "game_state")
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [])
        session.draw_pile = [card(CardType.EXPLODING_KITTEN, "ek")]
        alice.send_json({"type": "draw_card"})
        recv_until(viewer, "game_end")
        bob.send_json({"type": "restart_game"})
        room = recv_until(viewer, "lobby_state")
        while room["status"] != "waiting":
            room = recv_until(viewer, "lobby_state")
        assert viewer_id in [p["player_id"] for p in room["players"]]
        assert room["spectators"] == []


def test_token_expiry_is_counted_from_last_activity(client, monkeypatch):
    monkeypatch.setattr(config, "TOKEN_EXPIRY_SECONDS", 10)
    with client.websocket_connect("/ws") as ws:
        resp = join_ok(ws, "Alice")
        state.player_registry[resp["player_id"]]["token_created_at"] -= 60
        assert_alive(ws)  # aktivita posune platnost tokenu
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "reconnect", "token": resp["token"]})
        assert recv_until(ws, "reconnect_ok")["player_id"] == resp["player_id"]


def test_reconnect_from_another_window_replaces_old_connection(client):
    with ExitStack() as stack:
        first = stack.enter_context(client.websocket_connect("/ws"))
        resp = join_ok(first, "Alice")
        second = stack.enter_context(client.websocket_connect("/ws"))
        second.send_json({"type": "reconnect", "token": resp["token"]})
        recv_until(second, "reconnect_ok")
        with pytest.raises(WebSocketDisconnect) as exc:
            first.receive_json()
        assert exc.value.code == 4001
        assert state.connected_clients[resp["player_id"]] is not None
        assert_alive(second)


def test_resume_after_browser_restart_is_refused_while_session_is_active(client):
    with ExitStack() as stack:
        first = stack.enter_context(client.websocket_connect("/ws"))
        resp = join_ok(first, "Alice")
        second = stack.enter_context(client.websocket_connect("/ws"))
        second.send_json({"type": "reconnect", "token": resp["token"], "resume": True})
        error = recv_until(second, "error")
        assert error["code"] == "session_active" and error["player_name"] == "Alice"
        assert_alive(first)


def test_page_reload_in_waiting_room_keeps_player_in_room(client):
    with ExitStack() as stack:
        players = open_players(client, stack, ["Alice"])
        bob_cm = client.websocket_connect("/ws")
        bob = bob_cm.__enter__()
        bob_resp = join_ok(bob, "Bob")
        lobby_id = create_room(players + [(bob, bob_resp["player_id"])])
        room = drop_connection(bob_cm, bob, players[0][0], "lobby_state")["lobby_state"]
        bob_view = next(p for p in room["players"] if p["name"] == "Bob")
        assert bob_view["connected"] is False and bob_view["reconnect_seconds_left"] > 0
        bob = stack.enter_context(client.websocket_connect("/ws"))
        bob.send_json({"type": "reconnect", "token": bob_resp["token"]})
        assert recv_until(bob, "lobby_joined")["lobby_id"] == lobby_id


def test_player_who_does_not_return_is_removed_after_grace(client):
    with ExitStack() as stack:
        players = open_players(client, stack, ["Alice", "Cyril"])
        bob_cm = client.websocket_connect("/ws")
        bob = bob_cm.__enter__()
        bob_resp = join_ok(bob, "Bob")
        lobby_id = create_room(players + [(bob, bob_resp["player_id"])])
        for ws in (players[0][0], players[1][0], bob):
            ws.send_json({"type": "set_ready", "ready": True})
        for ws in (players[0][0], players[1][0], bob):
            recv_until(ws, "game_state")
        received = drop_connection(bob_cm, bob, players[0][0], "game_state")
        assert received["player_disconnected"]["grace_seconds"] == config.DISCONNECT_GRACE_SECONDS
        client.portal.call(connections.process_heartbeats, time.time() + config.DISCONNECT_GRACE_SECONDS + 1)
        left = recv_until(players[0][0], "player_left")
        assert left["player_name"] == "Bob" and left["reason"] == "timeout"
        assert session_of(lobby_id).get_player(bob_resp["player_id"]) is None


def test_winner_is_announced_when_last_opponent_times_out(client):
    with ExitStack() as stack:
        players = open_players(client, stack, ["Alice"])
        bob_cm = client.websocket_connect("/ws")
        bob = bob_cm.__enter__()
        bob_resp = join_ok(bob, "Bob")
        create_room(players + [(bob, bob_resp["player_id"])])
        for ws in (players[0][0], bob):
            ws.send_json({"type": "set_ready", "ready": True})
        for ws in (players[0][0], bob):
            recv_until(ws, "game_state")
        drop_connection(bob_cm, bob, players[0][0], "game_state")
        client.portal.call(connections.process_heartbeats, time.time() + config.DISCONNECT_GRACE_SECONDS + 1)
        assert recv_until(players[0][0], "game_end")["winner_name"] == "Alice"


def test_game_starts_when_last_unready_player_leaves(client):
    with ExitStack() as stack:
        (alice, _), (bob, _), (cyril, _) = players = open_players(client, stack, ["Alice", "Bob", "Cyril"])
        create_room(players)
        alice.send_json({"type": "set_ready", "ready": True})
        bob.send_json({"type": "set_ready", "ready": True})
        recv_until(alice, "lobby_state")
        cyril.send_json({"type": "leave_room"})
        assert recv_until(alice, "game_state")["status"] == "playing"


def test_default_lobby_names_are_unique(client):
    with ExitStack() as stack:
        (a, _), (b, _) = open_players(client, stack, ["Alice", "Bob"])
        a.send_json({"type": "create_lobby", "name": ""})
        b.send_json({"type": "create_lobby", "name": ""})
        names = {recv_until(a, "lobby_joined")["lobby_name"], recv_until(b, "lobby_joined")["lobby_name"]}
        assert names == {"Místnost 1", "Místnost 2"}


def test_admin_can_remove_player_during_game(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Admin", "Bob", "Cyril"], admin="Admin")
        (admin, _), (bob, bob_id), (cyril, _) = players
        admin.send_json({"type": "remove_player", "target_player_id": bob_id})
        assert recv_until(bob, "you_were_removed")
        assert recv_until(cyril, "player_removed")["player_name"] == "Bob"
        assert session_of(lobby_id).get_player(bob_id) is None
        assert session_of(lobby_id).status.value == "playing"


def test_winner_is_announced_when_player_on_turn_leaves(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, alice_id), (bob, bob_id) = players
        rig_turn(session_of(lobby_id), bob_id, [])
        bob.send_json({"type": "leave_room"})
        end = recv_until(alice, "game_end")
        assert end["winner_id"] == alice_id
