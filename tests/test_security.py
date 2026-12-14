"""Bezpečnostní testy: únik herních tajemství, admin režim, validace vstupů, limity."""
import json
import os
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import config, game_flow, main, state
from app.security import RateLimiter
from app.models import CardType
from tests.helpers import (
    ADMIN_PASSWORD, assert_alive, card, create_room, join, join_ok, run_timers,
    open_players, recv_until, rig_turn, session_of, start_game,
)

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Únik herních tajemství (cheat přes vývojářské nástroje prohlížeče)
# ---------------------------------------------------------------------------
def test_see_future_cards_are_sent_only_to_actor(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob", "Cyril"])
        (alice, alice_id), (bob, _), (cyril, _) = players
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [card(CardType.SEE_FUTURE, "sf")])
        session.draw_pile = [card(CardType.SKIP, f"tajna-{i}") for i in range(5)]

        alice.send_json({"type": "play_card", "card_id": "sf"})
        mine = recv_until(alice, "see_future")
        assert [c["type"] for c in mine["cards"]] == ["SKIP", "SKIP", "SKIP"]
        assert "tajna" not in json.dumps(mine), "ani hráč nedostane ID karet v balíčku"
        for other in (bob, cyril):
            msgs = [other.receive_json() for _ in range(3)]  # action_pending, action_resolved, game_state
            assert [m["type"] for m in msgs] == ["action_pending", "action_resolved", "game_state"]
            assert "tajna" not in json.dumps(msgs)


def test_shuffle_does_not_reveal_draw_pile_order(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, alice_id), (bob, _) = players
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [card(CardType.SHUFFLE, "sh")])
        session.draw_pile = [card(CardType.SKIP, f"poradi-{i}") for i in range(6)]
        alice.send_json({"type": "play_card", "card_id": "sh"})
        for ws in (alice, bob):
            msgs = [ws.receive_json() for _ in range(3)]
            assert "poradi" not in json.dumps(msgs)


def test_draw_pile_is_never_sent_to_players(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, alice_id), (bob, _) = players
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [card(CardType.SKIP, "sk")])
        session.draw_pile = [card(CardType.EXPLODING_KITTEN, "balicek-ek")] + \
            [card(CardType.SKIP, f"balicek-{i}") for i in range(3)]
        alice.send_json({"type": "play_card", "card_id": "sk"})
        state = recv_until(bob, "game_state")
        assert "balicek" not in json.dumps(state)
        assert state["draw_pile_size"] == 4


# ---------------------------------------------------------------------------
# Admin režim (Super Power)
# ---------------------------------------------------------------------------
def test_no_default_admin_password_in_code():
    env = {k: v for k, v in os.environ.items() if k != "ADMIN_PASSWORD"}
    out = subprocess.run(
        [sys.executable, "-c", "from app import config; print(repr(config.ADMIN_PASSWORD))"],
        cwd=ROOT, env=env, capture_output=True, text=True, check=True,
    )
    assert out.stdout.strip() == "''"


def test_admin_disabled_without_password(client, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "")
    with client.websocket_connect("/ws") as ws:
        # dřívější výchozí hesla z kódu a compose
        for attempt in ("TajneHeslo", "TvojeSilneHeslo123"):
            assert join(ws, "Hacker", attempt)["message"] == "Admin režim není na serveru povolen"
        # prázdné heslo = běžný hráč
        resp = join(ws, "Hacker", "")
        assert resp["type"] == "join_ok" and resp["is_super_power"] is False


def test_admin_login_with_correct_password(client):
    with client.websocket_connect("/ws") as ws:
        assert join_ok(ws, "Admin", ADMIN_PASSWORD)["is_super_power"] is True


def test_admin_wrong_password(client):
    with client.websocket_connect("/ws") as ws:
        assert join(ws, "Admin", "spatne")["message"] == "Nesprávné heslo"
        assert state.player_registry == {}


def test_admin_bruteforce_lockout(client, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_MAX_FAILED_ATTEMPTS", 3)
    with client.websocket_connect("/ws") as ws:
        for _ in range(3):
            assert join(ws, "Admin", "hadam")["message"] == "Nesprávné heslo"
        # Po zablokování neprojde ani správné heslo
        resp = join(ws, "Admin", ADMIN_PASSWORD)
        assert resp["message"] == "Příliš mnoho neúspěšných pokusů, zkuste to později"
        # Běžné přihlášení bez hesla funguje dál
        assert join(ws, "Hráč")["type"] == "join_ok"


def test_admin_lockout_expires(client, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_MAX_FAILED_ATTEMPTS", 1)
    monkeypatch.setattr(config, "ADMIN_LOCKOUT_SECONDS", 0)
    with client.websocket_connect("/ws") as ws:
        assert join(ws, "Admin", "hadam")["message"] == "Nesprávné heslo"
        assert join(ws, "Admin", ADMIN_PASSWORD)["type"] == "join_ok"


@pytest.mark.parametrize("msg", [
    {"type": "view_deck"},
    {"type": "end_game"},
])
def test_admin_only_messages_ignored_for_players(client, msg):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        alice, _ = players[0]
        alice.send_json(msg)
        alice.send_json({"type": "ping"})
        assert alice.receive_json()["type"] == "pong"  # žádný deck_view ani game_end
        assert session_of(lobby_id).status.value == "playing"


def test_remove_player_requires_admin(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, _), (_, bob_id) = players
        alice.send_json({"type": "remove_player", "target_player_id": bob_id})
        assert recv_until(alice, "error")["message"] == "Nemáte oprávnění"
        assert session_of(lobby_id).get_player(bob_id) is not None


def test_delete_lobby_requires_admin(client):
    with ExitStack() as stack:
        players = open_players(client, stack, ["Alice", "Bob"])
        lobby_id = create_room(players[:1])
        bob, _ = players[1]
        bob.send_json({"type": "delete_lobby", "lobby_id": lobby_id})
        assert recv_until(bob, "error")["message"] == "Nemáte oprávnění"
        assert lobby_id in state.lobbies


def test_admin_can_view_deck(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Admin", "Bob"], admin="Admin")
        admin_ws, _ = players[0]
        admin_ws.send_json({"type": "view_deck"})
        deck = recv_until(admin_ws, "deck_view")
        assert deck["count"] == len(session_of(lobby_id).draw_pile)


# ---------------------------------------------------------------------------
# Validace vstupů
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("raw", ["{nevalidni json", "[1, 2, 3]", '"text"', '{"type": 42}', "{}"])
def test_malformed_messages(client, raw):
    with client.websocket_connect("/ws") as ws:
        ws.send_text(raw)
        assert ws.receive_json()["message"] == "Neplatný formát zprávy"
        assert_alive(ws)


def test_oversized_message_rejected(client, monkeypatch):
    monkeypatch.setattr(config, "MAX_WS_MESSAGE_SIZE", 100)
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "join", "name": "x" * 200}))
        assert ws.receive_json()["message"] == "Zpráva je příliš velká"
        assert state.player_registry == {}


@pytest.mark.parametrize("field_value", [["a"], {"a": 1}, 123, None, ""])
def test_wrong_field_types_do_not_break_connection(client, field_value):
    """Nehashovatelné typy (seznam, objekt) dřív shodily zpracování výjimkou."""
    with client.websocket_connect("/ws") as ws:
        join_ok(ws, "Alice")
        for msg_type in ("join_lobby", "delete_lobby"):
            ws.send_json({"type": msg_type, "lobby_id": field_value})
            assert recv_until(ws, "error")["type"] == "error"
        ws.send_json({"type": "reconnect", "token": field_value})
        assert recv_until(ws, "error")["type"] == "error"
        assert_alive(ws)


def test_wrong_card_id_type_during_game(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, alice_id), (_, bob_id) = players
        rig_turn(session_of(lobby_id), alice_id, [card(CardType.FAVOR, "fav")])
        alice.send_json({"type": "play_card", "card_id": {"id": "fav"}})
        assert recv_until(alice, "error")["message"] == "Karta není v ruce"
        alice.send_json({"type": "play_card", "card_id": "fav", "target_player_id": [bob_id]})
        assert recv_until(alice, "error")["message"] == "Vyber hráče"
        alice.send_json({"type": "play_combo", "card_ids": "fav"})
        assert recv_until(alice, "error")["message"] == "Neplatný výběr karet"
        alice.send_json({"type": "play_combo", "card_ids": [{"x": 1}, "a"]})
        assert recv_until(alice, "error")["message"] == "Neplatný výběr karet"
        alice.send_json({"type": "choose", "card_id": ["x"], "position": "1"})
        assert recv_until(alice, "error")["message"] == "Teď se nic nevybírá"
        alice.send_json({"type": "update_settings", "settings": ["x"]})
        assert recv_until(alice, "error")["type"] == "error"
        assert_alive(alice)


def test_name_control_characters_are_removed(client):
    with client.websocket_connect("/ws") as ws:
        resp = join_ok(ws, "  Pe\npa\t‮Novák\x00 ")
        assert state.player_registry[resp["player_id"]]["name"] == "Pe pa Novák"


def test_invisible_characters_cannot_impersonate(client):
    with ExitStack() as stack:
        open_players(client, stack, ["Pepa"])
        ws = stack.enter_context(client.websocket_connect("/ws"))
        assert join(ws, "Pe​pa")["message"] == "Jméno je již obsazené"
        assert join(ws, "​‍\n")["message"] == "Jméno je povinné"


def test_name_must_be_string_and_short(client):
    with client.websocket_connect("/ws") as ws:
        assert join(ws, {"jmeno": "x"})["message"] == "Jméno je povinné"
        assert join(ws, "x" * (config.MAX_PLAYER_NAME_LENGTH + 1))["message"].startswith("Jméno je příliš dlouhé")


def test_lobby_name_is_cleaned_and_truncated(client):
    with client.websocket_connect("/ws") as ws:
        join_ok(ws, "Alice")
        ws.send_json({"type": "create_lobby", "name": "Doupě\n​" + "x" * 100})
        lobby_id = recv_until(ws, "lobby_joined")["lobby_id"]
        name = state.lobbies[lobby_id].name
        assert name.startswith("Doupě x")
        assert len(name) <= config.MAX_LOBBY_NAME_LENGTH
        assert "\n" not in name and "​" not in name


def test_reconnect_cannot_switch_identity_on_live_connection(client):
    with ExitStack() as stack:
        (alice, alice_id), (bob, _) = open_players(client, stack, ["Alice", "Bob"])
        alice_token = state.player_registry[alice_id]["token"]
        bob.send_json({"type": "reconnect", "token": alice_token})
        assert recv_until(bob, "error")["message"] == "Již jste přihlášeni"
        assert state.connected_clients[alice_id] is not None


def test_actions_require_login(client):
    with client.websocket_connect("/ws") as ws:
        for msg_type in ("create_lobby", "join_lobby", "set_ready", "play_card",
                         "draw_card", "restart_game", "remove_player"):
            ws.send_json({"type": msg_type})
            assert recv_until(ws, "error")["message"] == "Nejste přihlášeni"


# ---------------------------------------------------------------------------
# Limity a ochrana před zahlcením
# ---------------------------------------------------------------------------
def test_rate_limit(client, monkeypatch):
    monkeypatch.setattr(state, "rate_limiter", RateLimiter(3))
    with client.websocket_connect("/ws") as ws:
        for _ in range(5):
            ws.send_json({"type": "ping"})
        types = [ws.receive_json()["type"] for _ in range(5)]
        assert types[:3] == ["pong", "pong", "pong"]
        assert types[3:] == ["error", "error"]


def test_connection_limit_per_ip(client, monkeypatch):
    monkeypatch.setattr(config, "MAX_CONNECTIONS_PER_IP", 2)
    with ExitStack() as stack:
        for _ in range(2):
            assert_alive(stack.enter_context(client.websocket_connect("/ws")))
        ws = stack.enter_context(client.websocket_connect("/ws"))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4029


def test_registration_limit_per_ip(client, monkeypatch):
    """Aktivní registrace z jedné IP jsou omezené."""
    monkeypatch.setattr(config, "MAX_REGISTRATIONS_PER_IP", 2)
    with ExitStack() as stack:
        open_players(client, stack, ["Bot0", "Bot1"])
        ws = stack.enter_context(client.websocket_connect("/ws"))
        assert join(ws, "Bot2")["message"].startswith("Z této sítě je přihlášeno příliš mnoho hráčů")


def test_lobby_limit_per_ip(client, monkeypatch):
    monkeypatch.setattr(config, "MAX_LOBBIES_PER_IP", 1)
    with ExitStack() as stack:
        (alice, _), (bob, _) = open_players(client, stack, ["Alice", "Bob"])
        alice.send_json({"type": "create_lobby", "name": "A"})
        recv_until(alice, "lobby_joined")
        bob.send_json({"type": "create_lobby", "name": "B"})
        assert "nejvýše 1" in recv_until(bob, "error")["message"]
        assert len(state.lobbies) == 1


def test_disallowed_origin_rejected(client, monkeypatch):
    monkeypatch.setattr(config, "ALLOWED_ORIGINS", ["https://hra.example.cz"])
    with client.websocket_connect("/ws", headers={"origin": "https://zly-web.example"}) as ws:
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4003
    with client.websocket_connect("/ws", headers={"origin": "https://hra.example.cz"}) as ws:
        join_ok(ws, "Alice")


def test_unauthenticated_connection_times_out(client, monkeypatch):
    monkeypatch.setattr(config, "WS_AUTH_TIMEOUT", 0.3)
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "ping"})  # ping nepřihlášeného spojení lhůtu neprodlužuje
        assert ws.receive_json()["type"] == "pong"
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4008
    assert state.ip_connections["testclient"] == 0


def test_tokens_are_random_and_long(client):
    tokens = set()
    for i in range(3):
        with client.websocket_connect("/ws") as ws:
            tokens.add(join_ok(ws, f"Hráč{i}")["token"])
    assert len(tokens) == 3
    assert all(len(t) >= 40 for t in tokens)


# ---------------------------------------------------------------------------
# HTTP hlavičky a povrch aplikace
# ---------------------------------------------------------------------------
def test_security_headers(client):
    resp = client.get("/")
    h = resp.headers
    assert h["x-content-type-options"] == "nosniff"
    assert h["x-frame-options"] == "DENY"
    assert "x-xss-protection" not in h  # zastaralá hlavička
    csp = h["content-security-policy"]
    assert "script-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "object-src 'none'" in csp
    assert "unsafe-eval" not in csp


def test_csp_ignores_malicious_host_header(client):
    resp = client.get("/health", headers={"host": "evil.example; script-src *"})
    csp = resp.headers["content-security-policy"]
    assert "evil" not in csp
    assert "script-src 'self';" in csp


def test_pages_have_no_inline_scripts(client):
    """CSP script-src 'self' by inline skripty zablokovala."""
    for path in ("/", "/super_power"):
        html = client.get(path).text
        assert "<script>" not in html
        assert " onclick=" not in html


def test_api_docs_are_disabled(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_static_path_traversal(client):
    for path in ("/static/../main.py", "/static/%2e%2e/main.py", "/static/..%2fmain.py"):
        resp = client.get(path)
        assert resp.status_code == 404
        assert "ADMIN_PASSWORD" not in resp.text


def test_only_token_errors_carry_auth_code(client):
    """Klient maže session jen při chybě tokenu - jiné chyby hráče neodhlásí."""
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, alice_id), (_, bob_id) = players
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [card(CardType.FAVOR, "fav")])
        session.get_player(bob_id).hand = []
        alice.send_json({"type": "play_card", "card_id": "fav", "target_player_id": bob_id})
        err = recv_until(alice, "error")
        assert err["message"] == "Hráč nemá žádné karty"
        assert "code" not in err
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "reconnect", "token": "neplatny"})
        assert recv_until(ws, "error")["code"] == "invalid_token"
        ws.send_json({"type": "reconnect"})
        assert recv_until(ws, "error")["code"] == "token_required"


def test_server_error_page_does_not_leak_details(monkeypatch):
    class BrokenPages(dict):
        def __getitem__(self, key):
            raise RuntimeError("tajny-detail-chyby")

    monkeypatch.setattr(main, "PAGES", BrokenPages())
    with TestClient(main.app, raise_server_exceptions=False) as c:
        resp = c.get("/", headers={"accept": "text/html"})
    assert resp.status_code == 500
    assert "Něco se pokazilo" in resp.text
    assert "tajny-detail-chyby" not in resp.text


def test_favor_card_is_visible_only_to_thief_and_victim(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob", "Cyril"])
        (alice, alice_id), (bob, bob_id), (cyril, _) = players
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [card(CardType.FAVOR, "fav")])
        session.get_player(bob_id).hand = [card(CardType.SKIP, "bobova-karta"), card(CardType.NOPE, "bob-nope")]

        alice.send_json({"type": "play_card", "card_id": "fav", "target_player_id": bob_id})
        choice = recv_until(bob, "game_state")["pending_choice"]
        assert choice["kind"] == "favor" and choice["chooser_id"] == bob_id
        bob.send_json({"type": "choose", "card_id": "bobova-karta"})
        assert recv_until(alice, "card_received")["card"]["id"] == "bobova-karta"
        assert recv_until(bob, "card_lost")["card"]["id"] == "bobova-karta"
        cyril_msgs = []
        while not cyril_msgs or cyril_msgs[-1]["type"] != "choice_resolved":
            cyril_msgs.append(cyril.receive_json())
        assert "bobova-karta" not in json.dumps(cyril_msgs)
        assert "Přeskoč" not in json.dumps(cyril_msgs)


def test_nope_during_window_stops_favor(client, monkeypatch):
    monkeypatch.setattr(config, "NOPE_WINDOW_SECONDS", 30)
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob"])
        (alice, alice_id), (bob, bob_id) = players
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [card(CardType.FAVOR, "fav")])
        session.get_player(bob_id).hand = [card(CardType.SKIP, "bob-skip"), card(CardType.NOPE, "bob-nope")]
        alice.send_json({"type": "play_card", "card_id": "fav", "target_player_id": bob_id})
        recv_until(bob, "action_pending")
        bob.send_json({"type": "play_card", "card_id": "bob-nope"})
        recv_until(alice, "nope_played")
        run_timers(client)
        assert recv_until(alice, "action_resolved")["cancelled"] is True
        assert session.pending_choice is None
        assert [c.id for c in session.get_player(bob_id).hand] == ["bob-skip"]


def test_choice_cannot_be_made_by_other_player(client):
    with ExitStack() as stack:
        players, lobby_id = start_game(client, stack, ["Alice", "Bob", "Cyril"])
        (alice, alice_id), (bob, bob_id), (cyril, _) = players
        session = session_of(lobby_id)
        rig_turn(session, alice_id, [card(CardType.FAVOR, "fav")])
        session.get_player(bob_id).hand = [card(CardType.SKIP, "b1"), card(CardType.NOPE, "b2")]
        alice.send_json({"type": "play_card", "card_id": "fav", "target_player_id": bob_id})
        recv_until(cyril, "game_state")
        for ws in (alice, cyril):
            ws.send_json({"type": "choose", "card_id": "b1"})
            assert recv_until(ws, "error")["message"] == "Teď vybírá jiný hráč"
        bob.send_json({"type": "choose", "card_id": "nema-takovou"})
        assert recv_until(bob, "error")["message"] == "Vyber kartu ze své ruky"
        assert len(session.get_player(bob_id).hand) == 2


def test_abandoned_registrations_do_not_block_new_players(client, monkeypatch):
    """Přihlásit se a odpojit v cyklu dřív zaplnilo server - opuštěné registrace se uvolní."""
    monkeypatch.setattr(config, "MAX_REGISTRATIONS_PER_IP", 2)
    for i in range(5):
        with client.websocket_connect("/ws") as ws:
            join_ok(ws, f"Bot{i}")
    assert len(state.player_registry) <= 2


def test_name_of_abandoned_registration_can_be_reused(client):
    with client.websocket_connect("/ws") as ws:
        join_ok(ws, "Pepa")
    with client.websocket_connect("/ws") as ws:
        assert join(ws, "pepa")["type"] == "join_ok"


def test_admin_flag_is_visible_only_to_admin_itself(client):
    with ExitStack() as stack:
        (admin, admin_id), (bob, bob_id) = players = open_players(client, stack, ["Admin", "Bob"], admin="Admin")
        create_room(players)
        bob.send_json({"type": "set_ready", "ready": True})
        seen_by_bob = recv_until(bob, "lobby_state")
        assert all(p["is_super_power"] is False for p in seen_by_bob["players"])
        seen_by_admin = recv_until(admin, "lobby_state")
        assert next(p for p in seen_by_admin["players"] if p["player_id"] == admin_id)["is_super_power"] is True


@pytest.mark.parametrize("origin, headers, allowed", [
    ("http://testserver", {}, True),
    ("https://zly-web.example", {}, False),
    ("https://hra.example.cz", {"x-forwarded-host": "hra.example.cz"}, True),
])


def test_same_origin_is_default(client, monkeypatch, origin, headers, allowed):
    monkeypatch.setattr(config, "ALLOWED_ORIGINS", [])
    with client.websocket_connect("/ws", headers={"origin": origin, **headers}) as ws:
        if allowed:
            assert_alive(ws)
        else:
            with pytest.raises(WebSocketDisconnect) as exc:
                ws.receive_json()
            assert exc.value.code == 4003


def test_wildcard_origin_allows_everything(client, monkeypatch):
    monkeypatch.setattr(config, "ALLOWED_ORIGINS", ["*"])
    with client.websocket_connect("/ws", headers={"origin": "https://kdokoliv.example"}) as ws:
        assert_alive(ws)
