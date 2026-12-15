"""Boti: rozhodování (čisté funkce), správa v místnosti a hra s nimi."""
import random
import time
from contextlib import ExitStack

import pytest

from app import bots, config, game_flow, game_logic, state
from app.game_logic import GameError
from app.models import CardType, GameSession, GameStatus, Player
from tests.helpers import (bot_step, card, create_room, join_ok, open_players, recv_until,
                           rig_turn, session_of)


class FixedRandom(random.Random):
    """random() vrací pořád stejné číslo: 0.0 = každá šance vyjde, 0.99 = žádná."""

    def __init__(self, value: float):
        super().__init__(1)
        self.value = value

    def random(self):
        return self.value


def make_session(bot_hand, other_hand=None, pile=None):
    bot = Player(player_id="bot", name="Robo Ferda", token="", is_bot=True, hand=list(bot_hand))
    other = Player(player_id="hum", name="Alice", token="t",
                   hand=list(other_hand) if other_hand is not None
                   else [card(CardType.SKIP, "o1"), card(CardType.CAT_MICKA, "o2")])
    s = GameSession(status=GameStatus.PLAYING, players=[bot, other])
    s.draw_pile = pile if pile is not None else [card(CardType.SKIP, f"d{i}") for i in range(10)]
    s.current_player_id = "bot"
    s.pending_turns = {"bot": 1}
    return s, bot, other


def see_future(session, bot, *types):
    bots.observe(session, bot, {"type": "see_future", "cards": [{"type": t.value} for t in types]})


# ---------------------------------------------------------------------------
# Rozhodování
# ---------------------------------------------------------------------------
def test_bot_avoids_kitten_it_has_seen():
    pile = [card(CardType.EXPLODING_KITTEN, "ek")] + [card(CardType.SKIP, f"d{i}") for i in range(5)]
    s, bot, _ = make_session([card(CardType.SKIP, "skip"), card(CardType.CAT_MICKA, "c")], pile=pile)
    see_future(s, bot, CardType.EXPLODING_KITTEN, CardType.SKIP, CardType.SKIP)
    move = bots.decide_turn(s, bot, FixedRandom(0.99))
    assert move["action"] == "play" and move["card_ids"] == ["skip"]


def test_bot_forgets_seen_cards_after_shuffle_or_draw():
    s, bot, _ = make_session([card(CardType.DEFUSE, "def")])
    see_future(s, bot, CardType.EXPLODING_KITTEN, CardType.SKIP, CardType.SKIP)
    assert bots.known_top(s, bot) == CardType.EXPLODING_KITTEN
    s.shuffle_count += 1
    assert bots.known_top(s, bot) is None
    see_future(s, bot, CardType.SKIP, CardType.SKIP, CardType.SKIP)
    s.draw_pile.pop(0)  # někdo mezitím lízl
    assert bots.known_top(s, bot) is None


def test_bot_draws_when_deck_is_safe():
    s, bot, _ = make_session([card(CardType.CAT_MICKA, "c"), card(CardType.DEFUSE, "def")])
    assert bots.decide_turn(s, bot, FixedRandom(0.99)) == {"action": "draw"}


def test_bot_looks_into_future_when_risky():
    pile = [card(CardType.EXPLODING_KITTEN, f"ek{i}") for i in range(2)] + \
        [card(CardType.SKIP, f"d{i}") for i in range(3)]
    s, bot, _ = make_session([card(CardType.SEE_FUTURE, "see"), card(CardType.DEFUSE, "def")], pile=pile)
    move = bots.decide_turn(s, bot, FixedRandom(0.0))
    assert move["card_ids"] == ["see"]


def test_bot_steals_with_cat_pair_from_opponent():
    s, bot, _ = make_session([card(CardType.CAT_MICKA, "c1"), card(CardType.CAT_MICKA, "c2"),
                              card(CardType.DEFUSE, "def")])
    move = bots.decide_turn(s, bot, FixedRandom(0.0))
    assert sorted(move["card_ids"]) == ["c1", "c2"] and move["target_id"] == "hum"


def test_bot_plays_at_most_a_few_cards_per_turn():
    s, bot, _ = make_session([card(CardType.FAVOR, f"f{i}") for i in range(8)])
    moves = [bots.decide_turn(s, bot, FixedRandom(0.0)) for _ in range(bots.MAX_PLAYS_PER_TURN + 1)]
    assert moves[-1] == {"action": "draw"}


def test_bot_gives_its_cheapest_card_for_favor():
    s, bot, _ = make_session([card(CardType.DEFUSE, "def"), card(CardType.ATTACK, "att"),
                              card(CardType.CAT_MICKA, "cat")])
    s.pending_choice = {"kind": "favor", "chooser_id": "bot", "beneficiary_id": "hum", "deadline": 0}
    assert bots.decide_choice(s, bot, FixedRandom(0.5)) == {"card_id": "cat"}


def test_bot_takes_defuse_from_discard_pile():
    s, bot, _ = make_session([])
    s.discard_pile = [card(CardType.SKIP, "s"), card(CardType.DEFUSE, "def"), card(CardType.CAT_PACKA, "c")]
    s.pending_choice = {"kind": "five", "chooser_id": "bot", "exclude_ids": [], "deadline": 0}
    assert bots.decide_choice(s, bot, FixedRandom(0.5)) == {"card_id": "def"}


@pytest.mark.parametrize("value", [0.0, 0.5, 0.9])
def test_bot_returns_kitten_to_valid_position(value):
    s, bot, _ = make_session([])
    s.pending_choice = {"kind": "defuse", "chooser_id": "bot", "card": card(CardType.EXPLODING_KITTEN, "ek"),
                        "deadline": 0}
    position = bots.decide_choice(s, bot, FixedRandom(value))["position"]
    assert 0 <= position <= len(s.draw_pile)


def _pending(card_type: str, actor: str, target=None, nopes: int = 0) -> dict:
    return {"id": 7, "player_id": actor, "kind": "card", "card_type": card_type,
            "card_types": [card_type], "card_ids": ["x"], "target_id": target,
            "named_type": None, "nopes": nopes, "nope_by": [], "deadline": 0}


def test_bot_nopes_favor_aimed_at_it_once():
    s, bot, _ = make_session([card(CardType.NOPE, "nope")])
    s.pending_action = _pending("FAVOR", "hum", target="bot")
    assert bots.decide_nope(s, bot, FixedRandom(0.0)) == "nope"
    assert bots.decide_nope(s, bot, FixedRandom(0.0)) is None  # o stejném stavu se nerozhoduje znovu


def test_bot_counters_nope_against_its_own_action():
    s, bot, _ = make_session([card(CardType.NOPE, "nope")])
    s.pending_action = _pending("SKIP", "bot", nopes=1)
    assert bots.decide_nope(s, bot, FixedRandom(0.0)) == "nope"


def test_bot_ignores_actions_that_do_not_hurt_it():
    s, bot, _ = make_session([card(CardType.NOPE, "nope")])
    s.pending_action = _pending("SHUFFLE", "hum")
    assert bots.decide_nope(s, bot, FixedRandom(0.0)) is None


@pytest.mark.parametrize("seed", range(40))
def test_bots_play_whole_games_with_valid_moves(seed):
    """Čtyři boti odehrají celou hru jen přes herní logiku: žádný jejich tah ani
    volba nesmí být neplatná (GameError by test shodil) a hra musí skončit."""
    rnd = random.Random(seed)
    s = GameSession(players=[Player(player_id=f"b{i}", name=f"Robo {i}", token="", is_bot=True)
                             for i in range(4)])
    game_logic.initialize_game(s, rnd)
    for _ in range(3000):
        if s.status != GameStatus.PLAYING:
            break
        alive = s.get_alive_players()
        if s.pending_action:
            noper = next(((b, cid) for b in alive if (cid := bots.decide_nope(s, b, rnd))), None)
            if noper:
                game_logic.play_nope(s, noper[0], noper[1])
                continue
            out = game_logic.resolve_action(s, 0, 20, rnd)
            for pid, messages in out["private"].items():
                for msg in messages:
                    bots.observe(s, s.get_player(pid), msg)
            continue
        if s.pending_choice:
            chooser = s.get_player(s.pending_choice["chooser_id"])
            game_logic.resolve_choice(s, chooser, bots.decide_choice(s, chooser, rnd), rnd)
            continue
        current = s.get_player(s.current_player_id)
        move = bots.decide_turn(s, current, rnd)
        if move["action"] == "play":
            game_logic.start_action(s, current, move["card_ids"], move["target_id"], move["named_type"])
            continue
        result = game_logic.draw_card(s, current, 0, 20, rnd)
        if result.get("defused"):
            continue
        if result.get("exploded") and len(s.get_alive_players()) <= 1:
            s.status = GameStatus.FINISHED
            break
        game_logic.end_turn(s)
    assert s.status == GameStatus.FINISHED
    assert len(s.get_alive_players()) == 1


# ---------------------------------------------------------------------------
# Boti v místnosti
# ---------------------------------------------------------------------------
def _room_with(client, stack, names):
    players = open_players(client, stack, names)
    lobby_id = create_room(players)
    return players, lobby_id


def test_owner_adds_and_removes_bot(client):
    with ExitStack() as stack:
        [(alice, _)], _ = _room_with(client, stack, ["Alice"])
        alice.send_json({"type": "add_bot"})
        room = recv_until(alice, "lobby_state")
        bot = next(p for p in room["players"] if p["is_bot"])
        assert bot["ready"] is True and bot["name"].startswith("Robo")
        assert room["max_players"] == config.MAX_PLAYERS_PER_LOBBY
        assert state.player_registry[bot["player_id"]]["is_bot"] is True
        assert state.player_registry[bot["player_id"]]["token"] == ""

        alice.send_json({"type": "remove_bot", "player_id": bot["player_id"]})
        room = recv_until(alice, "lobby_state")
        assert [p["name"] for p in room["players"]] == ["Alice"]
        assert bot["player_id"] not in state.player_registry


def test_only_owner_can_manage_bots(client):
    with ExitStack() as stack:
        [(alice, _), (bob, bob_id)], _ = _room_with(client, stack, ["Alice", "Bob"])
        bob.send_json({"type": "add_bot"})
        assert "zakladatel" in recv_until(bob, "error")["message"]
        alice.send_json({"type": "add_bot"})
        bot = next(p for p in recv_until(alice, "lobby_state")["players"] if p["is_bot"])
        bob.send_json({"type": "remove_bot", "player_id": bot["player_id"]})
        assert "zakladatel" in recv_until(bob, "error")["message"]
        # Lidského hráče jako bota odebrat nejde
        alice.send_json({"type": "remove_bot", "player_id": bob_id})
        assert recv_until(alice, "error")["message"] == "Bot nenalezen"


def _only_lobby():
    return next(iter(state.lobbies.values()))


def test_bots_fill_room_up_to_limit(client):
    with ExitStack() as stack:
        [(alice, _)], _ = _room_with(client, stack, ["Alice"])
        for _ in range(config.MAX_PLAYERS_PER_LOBBY - 1):
            alice.send_json({"type": "add_bot"})
            recv_until(alice, "lobby_state")
        names = [p.name for p in _only_lobby().session.players]
        assert len(names) == config.MAX_PLAYERS_PER_LOBBY and len(set(names)) == len(names)
        alice.send_json({"type": "add_bot"})
        assert "plná" in recv_until(alice, "error")["message"]


def test_adding_bot_does_not_start_game_by_surprise(client):
    with ExitStack() as stack:
        [(alice, alice_id)], lobby_id = _room_with(client, stack, ["Alice"])
        alice.send_json({"type": "set_ready", "ready": True})
        recv_until(alice, "lobby_state")
        alice.send_json({"type": "add_bot"})
        room = recv_until(alice, "lobby_state")
        assert room["status"] == "waiting" and room["can_start"] is False
        assert next(p for p in room["players"] if p["player_id"] == alice_id)["ready"] is False


def _solo_game_with_bot(client, stack):
    [(alice, alice_id)], lobby_id = _room_with(client, stack, ["Alice"])
    alice.send_json({"type": "add_bot"})
    recv_until(alice, "lobby_state")
    alice.send_json({"type": "set_ready", "ready": True})
    assert recv_until(alice, "game_state")["status"] == "playing"
    s = session_of(lobby_id)
    bot = next(p for p in s.players if p.is_bot)
    return alice, alice_id, s, bot


def test_bot_takes_its_turn(client):
    with ExitStack() as stack:
        alice, alice_id, s, bot = _solo_game_with_bot(client, stack)
        rig_turn(s, bot.player_id, [card(CardType.CAT_MICKA, "c1")])
        s.draw_pile = [card(CardType.SKIP, f"x{i}") for i in range(5)]
        bot_step(client)
        assert s.current_player_id == alice_id
        assert len(bot.hand) == 2
        # Ostatní vidí, že si bot lízl (ale ne jakou kartu)
        drew = recv_until(alice, "player_drew")
        assert drew["player_name"] == bot.name and "card" not in drew


def test_bot_answers_favor_with_nope(client, monkeypatch):
    monkeypatch.setattr(config, "NOPE_WINDOW_SECONDS", 1_000_000)
    monkeypatch.setattr(bots, "rng", FixedRandom(0.0))
    with ExitStack() as stack:
        alice, alice_id, s, bot = _solo_game_with_bot(client, stack)
        rig_turn(s, alice_id, [card(CardType.FAVOR, "fav")])
        bot.hand = [card(CardType.NOPE, "nope"), card(CardType.CAT_MICKA, "c1")]
        alice.send_json({"type": "play_card", "card_id": "fav", "target_player_id": bot.player_id})
        recv_until(alice, "action_pending")
        bot_step(client)
        nope = recv_until(alice, "nope_played")
        assert nope["player_name"] == bot.name and nope["cancelled"] is True


def test_bot_nope_reaction_fits_short_window(monkeypatch):
    """Okno pro Nené je krátké (výchozí 1 s): bot musí zareagovat včas,
    i s náhodnou přirážkou až o polovinu času na rozmyšlenou."""
    monkeypatch.setattr(config, "BOT_THINK_SECONDS", 1.2)
    monkeypatch.setattr(config, "NOPE_WINDOW_SECONDS", 1)
    s, _, _ = make_session([card(CardType.NOPE, "n1")])
    assert bots._think_seconds(s) == 1.2
    s.pending_action = {"id": 1, "player_id": "hum", "nopes": 0}
    assert bots._think_seconds(s) * 1.5 <= 0.5


def test_create_lobby_with_bots_starts_game_at_once(client):
    """Hra proti botům z úvodní stránky: místnost s boty a hra hned běží."""
    with ExitStack() as stack:
        [(alice, alice_id)] = open_players(client, stack, ["Alice"])
        alice.send_json({"type": "create_lobby", "bots": 3})
        joined = recv_until(alice, "lobby_joined")
        assert joined["lobby_name"] == "Alice proti botům"
        game = recv_until(alice, "game_state")
        assert game["status"] == "playing"
        s = state.lobbies[joined["lobby_id"]].session
        assert s.status == GameStatus.PLAYING
        assert [p.is_bot for p in s.players] == [False, True, True, True]
        assert state.lobbies[joined["lobby_id"]].owner_id == alice_id


def test_create_lobby_with_bots_keeps_custom_name(client):
    with ExitStack() as stack:
        [(alice, _)] = open_players(client, stack, ["Alice"])
        alice.send_json({"type": "create_lobby", "bots": 1, "name": "Trénink"})
        assert recv_until(alice, "lobby_joined")["lobby_name"] == "Trénink"
        recv_until(alice, "game_state")


@pytest.mark.parametrize("bad", [0, -1, config.MAX_PLAYERS_PER_LOBBY, "2", True, 2.5, [2]])
def test_create_lobby_rejects_invalid_bot_count(client, bad):
    with ExitStack() as stack:
        [(alice, _)] = open_players(client, stack, ["Alice"])
        alice.send_json({"type": "create_lobby", "bots": bad})
        assert "botů" in recv_until(alice, "error")["message"]
        assert state.lobbies == {}


def test_room_without_humans_is_deleted(client):
    with ExitStack() as stack:
        alice, alice_id, s, bot = _solo_game_with_bot(client, stack)
        alice.send_json({"type": "leave_room"})
        recv_until(alice, "lobby_left")
        assert state.lobbies == {}
        assert bot.player_id not in state.player_registry


def test_room_ownership_passes_to_human_not_bot(client):
    with ExitStack() as stack:
        (alice, alice_id), (bob, bob_id) = open_players(client, stack, ["Alice", "Bob"])
        lobby_id = create_room([(alice, alice_id)])
        alice.send_json({"type": "add_bot"})
        recv_until(alice, "lobby_state")
        bob.send_json({"type": "join_lobby", "lobby_id": lobby_id})
        recv_until(bob, "lobby_joined")
        alice.send_json({"type": "leave_room"})
        room = recv_until(bob, "lobby_state")
        while len(room["players"]) != 2:
            room = recv_until(bob, "lobby_state")
        assert room["owner_id"] == bob_id


def test_human_and_bots_finish_a_game(client):
    """Člověk (líže, volby za něj dojdou časem) proti třem botům až do konce hry."""
    with ExitStack() as stack:
        [(alice, alice_id)], lobby_id = _room_with(client, stack, ["Alice"])
        for _ in range(3):
            alice.send_json({"type": "add_bot"})
            recv_until(alice, "lobby_state")
        alice.send_json({"type": "set_ready", "ready": True})
        recv_until(alice, "game_state")
        lobby = state.lobbies[lobby_id]
        s = lobby.session
        human = s.get_player(alice_id)
        t = time.time()
        for _ in range(3000):
            if s.status != GameStatus.PLAYING:
                break
            if (s.current_player_id == alice_id and human.alive
                    and not s.pending_action and not s.pending_choice):
                try:
                    client.portal.call(game_flow.draw, lobby, human)
                except GameError:
                    client.portal.call(game_flow.draw, lobby, human, True)
            else:
                t += 100_000
                client.portal.call(game_flow.tick, t)
        assert s.status == GameStatus.FINISHED
        assert s.winner_id
