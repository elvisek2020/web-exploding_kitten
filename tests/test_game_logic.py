"""Jednotkové testy herní logiky (bez sítě)."""
import random

import pytest

from app.game_logic import (
    GameError, auto_choice, check_game_end, create_card, create_deck, draw_card, end_turn,
    initialize_game, kittens_in_deck, load_deck_config, play_nope, resolve_action,
    resolve_choice, start_action,
)
from app.models import CAT_TYPES, CardType, GameSession, GameStatus, Player, RoomSettings


def make_session(n: int = 3) -> GameSession:
    s = GameSession()
    s.players = [Player(player_id=f"p{i}", name=f"Hráč {i}", token=f"t{i}") for i in range(n)]
    return s


def ready(s: GameSession, current: str = "p0") -> GameSession:
    """Rozehraná hra s prázdnými rukama a známým balíčkem."""
    s.status = GameStatus.PLAYING
    s.current_player_id = current
    s.pending_turns = {current: 1}
    for p in s.players:
        p.hand = []
    s.draw_pile = [create_card(CardType.SKIP, f"d{i}") for i in range(10)]
    return s


def c(card_type: CardType, card_id: str):
    return create_card(card_type, card_id)


def play(s, pid, *card_ids, target=None, named=None):
    """Zahraje kartu/kombinaci a hned ji vyhodnotí (bez Nené)."""
    start_action(s, s.get_player(pid), list(card_ids), target, named)
    return resolve_action(s, rng=random.Random(1))


def all_card_ids(s: GameSession) -> list:
    ids = [x.id for x in s.draw_pile] + [x.id for x in s.discard_pile]
    for p in s.players:
        ids += [x.id for x in p.hand]
    if s.pending_choice and s.pending_choice.get("card"):
        ids.append(s.pending_choice["card"].id)  # koťátko čekající na vrácení
    return ids


# ---------------------------------------------------------------------------
# Balíček a start hry
# ---------------------------------------------------------------------------
def test_create_deck_counts():
    deck = create_deck(load_deck_config(), num_players=4, settings=RoomSettings(cat_cards=False))
    types = [x.type for x in deck]
    assert CardType.EXPLODING_KITTEN not in types  # koťátka se přidávají až po rozdání
    assert types.count(CardType.DEFUSE) == 3
    assert len(deck) == 52 + 3
    assert len({x.id for x in deck}) == len(deck), "ID karet musí být unikátní"


def test_deck_with_cat_cards_and_without_reverse():
    deck = create_deck(load_deck_config(), 3, RoomSettings(cat_cards=True, include_reverse=False))
    types = [x.type for x in deck]
    assert CardType.REVERSE not in types
    for cat in CAT_TYPES:
        assert types.count(cat) == 4


@pytest.mark.parametrize("n", [2, 3, 4, 5])
def test_initialize_game(n):
    s = make_session(n)
    initialize_game(s, random.Random(n))
    assert s.status == GameStatus.PLAYING
    assert s.current_player_id in [p.player_id for p in s.players]
    assert s.pending_turns == {s.current_player_id: 1}
    for p in s.players:
        assert len(p.hand) == 8
        assert any(x.type == CardType.DEFUSE for x in p.hand)
        assert not any(x.type == CardType.EXPLODING_KITTEN for x in p.hand)
    assert kittens_in_deck(s) == n - 1


def test_hard_mode_adds_kitten():
    s = make_session(3)
    s.settings.hard_mode = True
    initialize_game(s, random.Random(0))
    assert kittens_in_deck(s) == 3


def test_starting_player_is_random():
    starters = set()
    for seed in range(30):
        s = make_session(3)
        initialize_game(s, random.Random(seed))
        starters.add(s.current_player_id)
    assert starters == {"p0", "p1", "p2"}


def test_initialize_game_needs_two_players():
    s = make_session(1)
    initialize_game(s)
    assert s.status == GameStatus.WAITING


def test_load_deck_config_independent_of_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = load_deck_config()
    assert cfg["id"] == "base"
    assert sum(x["count"] for x in cfg["cards"]) == 52


def test_load_deck_config_rejects_path_traversal():
    assert load_deck_config("../../../etc/passwd")["id"] == "base"


# ---------------------------------------------------------------------------
# Lízání a Zneškodni
# ---------------------------------------------------------------------------
def test_draw_normal_card():
    s = ready(make_session())
    p = s.get_player("p0")
    assert draw_card(s, p)["card"].id == "d0"
    assert [x.id for x in p.hand] == ["d0"]


def test_draw_only_on_own_turn():
    s = ready(make_session())
    with pytest.raises(GameError, match="Není váš tah"):
        draw_card(s, s.get_player("p1"))


def test_defuse_lets_player_choose_position():
    s = ready(make_session())
    p = s.get_player("p0")
    p.hand = [c(CardType.DEFUSE, "def")]
    s.draw_pile.insert(0, c(CardType.EXPLODING_KITTEN, "ek"))
    assert draw_card(s, p) == {"defused": True}
    assert p.alive and p.hand == []
    assert s.discard_pile[-1].id == "def"
    assert s.pending_choice["kind"] == "defuse"
    # dokud koťátko nevrátí, nikdo nehraje
    with pytest.raises(GameError):
        draw_card(s, p)
    out = resolve_choice(s, p, {"position": 3})
    assert s.draw_pile[3].id == "ek"
    assert out["private"]["p0"][0] == {"type": "kitten_placed", "position": 3, "pile_size": 11}
    assert out["turn_ended"] and s.current_player_id == "p1"


@pytest.mark.parametrize("position", [-1, 11, "1", True, None])
def test_defuse_rejects_invalid_position(position):
    s = ready(make_session())
    p = s.get_player("p0")
    p.hand = [c(CardType.DEFUSE, "def")]
    s.draw_pile.insert(0, c(CardType.EXPLODING_KITTEN, "ek"))
    draw_card(s, p)
    with pytest.raises(GameError):
        resolve_choice(s, p, {"position": position})


def test_defuse_timeout_places_kitten_randomly():
    s = ready(make_session())
    p = s.get_player("p0")
    p.hand = [c(CardType.DEFUSE, "def")]
    s.draw_pile.insert(0, c(CardType.EXPLODING_KITTEN, "ek"))
    draw_card(s, p)
    out = auto_choice(s, random.Random(3))
    assert out["auto"] and kittens_in_deck(s) == 1
    assert s.pending_choice is None and s.current_player_id == "p1"


def test_draw_exploding_kitten_without_defuse():
    s = ready(make_session())
    p = s.get_player("p0")
    s.draw_pile.insert(0, c(CardType.EXPLODING_KITTEN, "ek"))
    assert draw_card(s, p)["exploded"] is True
    assert not p.alive and "p0" not in s.pending_turns


def test_draw_reshuffles_discard_pile():
    s = ready(make_session())
    s.draw_pile = []
    s.discard_pile = [c(CardType.SKIP, "x1")]
    assert draw_card(s, s.get_player("p0"))["card"].id == "x1"


def test_draw_empty():
    s = ready(make_session())
    s.draw_pile, s.discard_pile = [], []
    assert draw_card(s, s.get_player("p0")) == {"empty": True}


# ---------------------------------------------------------------------------
# Akční karty
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("card_type, message", [
    (CardType.DEFUSE, "Zneškodni se použije samo"),
    (CardType.NOPE, "Není žádná akce k zrušení"),
    (CardType.CAT_MICKA, "Kočičí karta se hraje jen v kombinaci"),
])
def test_cards_that_cannot_be_played_alone(card_type, message):
    s = ready(make_session())
    s.get_player("p0").hand = [c(card_type, "x")]
    with pytest.raises(GameError, match=message):
        start_action(s, s.get_player("p0"), ["x"])
    assert len(s.get_player("p0").hand) == 1


def test_card_not_in_hand():
    s = ready(make_session())
    with pytest.raises(GameError, match="Karta není v ruce"):
        start_action(s, s.get_player("p0"), ["cizi"])


def test_action_waits_for_nope_window():
    s = ready(make_session())
    s.get_player("p0").hand = [c(CardType.SKIP, "sk"), c(CardType.ATTACK, "at")]
    start_action(s, s.get_player("p0"), ["sk"], now=100, window=4)
    assert s.pending_action["deadline"] == 104
    assert s.current_player_id == "p0", "efekt se provede až po okně"
    with pytest.raises(GameError, match="Počkej"):
        start_action(s, s.get_player("p0"), ["at"])
    with pytest.raises(GameError, match="Počkej"):
        draw_card(s, s.get_player("p0"))
    resolve_action(s)
    assert s.current_player_id == "p1"


def test_skip_ends_turn():
    s = ready(make_session())
    s.get_player("p0").hand = [c(CardType.SKIP, "sk")]
    assert play(s, "p0", "sk")["turn_ended"]
    assert s.current_player_id == "p1"


@pytest.mark.parametrize("mode, first, second", [
    ("plus1", 2, 3), ("official", 2, 4), ("classic", 2, 2),
])
def test_attack_modes(mode, first, second):
    s = ready(make_session())
    s.settings.attack_mode = mode
    s.get_player("p0").hand = [c(CardType.ATTACK, "a1")]
    s.get_player("p1").hand = [c(CardType.ATTACK, "a2")]
    play(s, "p0", "a1")
    assert s.current_player_id == "p1" and s.pending_turns["p1"] == first
    play(s, "p1", "a2")
    assert s.current_player_id == "p2" and s.pending_turns["p2"] == second


def test_skip_under_attack_keeps_turn():
    s = ready(make_session(), current="p1")
    s.pending_turns = {"p1": 2}
    s.get_player("p1").hand = [c(CardType.SKIP, "sk")]
    play(s, "p1", "sk")
    assert s.current_player_id == "p1" and s.pending_turns["p1"] == 1


def test_reverse_changes_direction():
    s = ready(make_session())
    s.get_player("p0").hand = [c(CardType.REVERSE, "r")]
    play(s, "p0", "r")
    assert s.reverse_direction is True and s.current_player_id == "p2"


def test_see_future_is_private_and_without_card_ids():
    s = ready(make_session())
    s.draw_pile.insert(1, c(CardType.EXPLODING_KITTEN, "tajne-ek"))
    s.get_player("p0").hand = [c(CardType.SEE_FUTURE, "sf")]
    out = play(s, "p0", "sf")
    msg = out["private"]["p0"][0]
    assert msg["type"] == "see_future"
    assert [x["type"] for x in msg["cards"]] == ["SKIP", "EXPLODING_KITTEN", "SKIP"]
    assert "tajne-ek" not in str(out)
    assert out["public"] == {"cancelled": False}


def test_shuffle_keeps_cards():
    s = ready(make_session())
    before = sorted(x.id for x in s.draw_pile)
    s.get_player("p0").hand = [c(CardType.SHUFFLE, "sh")]
    play(s, "p0", "sh")
    assert sorted(x.id for x in s.draw_pile) == before


# ---------------------------------------------------------------------------
# Tohle si vezmu - cíl vybírá kartu
# ---------------------------------------------------------------------------
def test_favor_target_chooses_card():
    s = ready(make_session())
    s.get_player("p0").hand = [c(CardType.FAVOR, "f")]
    s.get_player("p1").hand = [c(CardType.SKIP, "sk"), c(CardType.NOPE, "no")]
    play(s, "p0", "f", target="p1")
    assert s.pending_choice["kind"] == "favor" and s.pending_choice["chooser_id"] == "p1"
    with pytest.raises(GameError, match="jiný hráč"):
        resolve_choice(s, s.get_player("p0"), {"card_id": "sk"})
    out = resolve_choice(s, s.get_player("p1"), {"card_id": "no"})
    assert [x.id for x in s.get_player("p0").hand] == ["no"]
    assert out["private"]["p0"][0]["type"] == "card_received"
    assert out["private"]["p1"][0]["type"] == "card_lost"


def test_favor_with_single_card_is_given_automatically():
    s = ready(make_session())
    s.get_player("p0").hand = [c(CardType.FAVOR, "f")]
    s.get_player("p1").hand = [c(CardType.SKIP, "sk")]
    play(s, "p0", "f", target="p1")
    assert s.pending_choice is None
    assert [x.id for x in s.get_player("p0").hand] == ["sk"]


@pytest.mark.parametrize("target, target_hand, error", [
    (None, [], "Vyber hráče"),
    ("p0", [], "sám od sebe"),
    ("p1", [], "nemá žádné karty"),
    ("neexistuje", [], "Neplatný cíl"),
])
def test_favor_invalid_target_keeps_card(target, target_hand, error):
    s = ready(make_session())
    p = s.get_player("p0")
    p.hand = [c(CardType.FAVOR, "f"), c(CardType.SKIP, "own")]
    with pytest.raises(GameError, match=error):
        start_action(s, p, ["f"], target)
    assert [x.id for x in p.hand] == ["f", "own"], "karta se při chybě nesmí spálit"
    assert s.discard_pile == []


# ---------------------------------------------------------------------------
# Nené
# ---------------------------------------------------------------------------
def test_nope_cancels_action_before_it_happens():
    s = ready(make_session())
    s.get_player("p0").hand = [c(CardType.SKIP, "sk")]
    s.get_player("p2").hand = [c(CardType.NOPE, "n1")]
    start_action(s, s.get_player("p0"), ["sk"], now=0, window=4)
    assert play_nope(s, s.get_player("p2"), "n1", now=2, window=4) == {"cancelled": True, "nopes": 1}
    assert s.pending_action["deadline"] == 6, "Nené prodlužuje okno"
    out = resolve_action(s)
    assert out["public"]["cancelled"] is True
    assert s.current_player_id == "p0", "zrušený Přeskoč tah neukončí"


def test_double_nope_restores_action():
    s = ready(make_session())
    s.get_player("p0").hand = [c(CardType.SKIP, "sk"), c(CardType.NOPE, "n2")]
    s.get_player("p1").hand = [c(CardType.NOPE, "n1")]
    start_action(s, s.get_player("p0"), ["sk"], window=4)
    play_nope(s, s.get_player("p1"), "n1")
    assert play_nope(s, s.get_player("p0"), "n2")["cancelled"] is False
    resolve_action(s)
    assert s.current_player_id == "p1"


def test_nope_cancelled_see_future_reveals_nothing():
    s = ready(make_session())
    s.get_player("p0").hand = [c(CardType.SEE_FUTURE, "sf")]
    s.get_player("p1").hand = [c(CardType.NOPE, "n")]
    start_action(s, s.get_player("p0"), ["sf"], window=4)
    play_nope(s, s.get_player("p1"), "n")
    assert resolve_action(s)["private"] == {}


def test_nope_cancelled_favor_takes_nothing():
    s = ready(make_session())
    s.get_player("p0").hand = [c(CardType.FAVOR, "f")]
    s.get_player("p1").hand = [c(CardType.SKIP, "sk"), c(CardType.NOPE, "n")]
    start_action(s, s.get_player("p0"), ["f"], "p1", window=4)
    play_nope(s, s.get_player("p1"), "n")
    resolve_action(s)
    assert s.pending_choice is None
    assert [x.id for x in s.get_player("p1").hand] == ["sk"]


def test_nope_needs_pending_action_and_nope_card():
    s = ready(make_session())
    s.get_player("p1").hand = [c(CardType.NOPE, "n"), c(CardType.SKIP, "sk")]
    with pytest.raises(GameError, match="Není žádná akce"):
        play_nope(s, s.get_player("p1"), "n")
    s.get_player("p0").hand = [c(CardType.SHUFFLE, "sh")]
    start_action(s, s.get_player("p0"), ["sh"], window=4)
    with pytest.raises(GameError, match="To není karta Nené"):
        play_nope(s, s.get_player("p1"), "sk")
    with pytest.raises(GameError, match="Karta není v ruce"):
        play_nope(s, s.get_player("p2"), "n")


def test_dead_player_cannot_nope():
    s = ready(make_session())
    s.get_player("p0").hand = [c(CardType.SHUFFLE, "sh")]
    s.get_player("p1").hand = [c(CardType.NOPE, "n")]
    s.get_player("p1").alive = False
    start_action(s, s.get_player("p0"), ["sh"], window=4)
    with pytest.raises(GameError, match="Hráč není aktivní"):
        play_nope(s, s.get_player("p1"), "n")


# ---------------------------------------------------------------------------
# Kombinace
# ---------------------------------------------------------------------------
def test_pair_steals_random_card():
    s = ready(make_session())
    s.get_player("p0").hand = [c(CardType.CAT_MICKA, "m1"), c(CardType.CAT_MICKA, "m2")]
    s.get_player("p1").hand = [c(CardType.DEFUSE, "def")]
    out = play(s, "p0", "m1", "m2", target="p1")
    assert [x.id for x in s.get_player("p0").hand] == ["def"]
    assert out["public"]["transfer"] == {"from_id": "p1", "to_id": "p0"}
    assert {x.id for x in s.discard_pile} == {"m1", "m2"}


def test_pair_of_action_cards_is_combo_not_action():
    s = ready(make_session())
    s.get_player("p0").hand = [c(CardType.SKIP, "s1"), c(CardType.SKIP, "s2")]
    s.get_player("p1").hand = [c(CardType.NOPE, "n")]
    play(s, "p0", "s1", "s2", target="p1")
    assert s.current_player_id == "p0", "pár Přeskoč je kombinace, tah nekončí"
    assert [x.id for x in s.get_player("p0").hand] == ["n"]


def test_triple_takes_named_card_or_misses():
    s = ready(make_session())
    s.get_player("p0").hand = [c(CardType.CAT_PACKA, f"k{i}") for i in range(3)] + \
        [c(CardType.CAT_FOUSEK, f"f{i}") for i in range(3)]
    s.get_player("p1").hand = [c(CardType.SKIP, "sk"), c(CardType.DEFUSE, "def")]
    out = play(s, "p0", "k0", "k1", "k2", target="p1", named="DEFUSE")
    assert out["public"]["hit"] and "def" in [x.id for x in s.get_player("p0").hand]
    out = play(s, "p0", "f0", "f1", "f2", target="p1", named="NOPE")
    assert out["public"]["missed"] and [x.id for x in s.get_player("p1").hand] == ["sk"]


def test_triple_requires_named_card():
    s = ready(make_session())
    s.get_player("p0").hand = [c(CardType.CAT_PACKA, f"k{i}") for i in range(3)]
    s.get_player("p1").hand = [c(CardType.SKIP, "sk")]
    for named in (None, "NESMYSL", "EXPLODING_KITTEN"):
        with pytest.raises(GameError):
            start_action(s, s.get_player("p0"), ["k0", "k1", "k2"], "p1", named)
    assert len(s.get_player("p0").hand) == 3


def test_five_different_takes_card_from_discard():
    s = ready(make_session())
    s.discard_pile = [c(CardType.DEFUSE, "stary-def")]
    hand = [c(t, f"x{i}") for i, t in enumerate(
        [CardType.SKIP, CardType.ATTACK, CardType.CAT_MICKA, CardType.CAT_PACKA, CardType.NOPE])]
    s.get_player("p0").hand = list(hand)
    play(s, "p0", *[x.id for x in hand])
    assert s.pending_choice["kind"] == "five"
    with pytest.raises(GameError):
        resolve_choice(s, s.get_player("p0"), {"card_id": "x0"})  # vlastní kombinaci vzít nelze
    resolve_choice(s, s.get_player("p0"), {"card_id": "stary-def"})
    assert [x.id for x in s.get_player("p0").hand] == ["stary-def"]


@pytest.mark.parametrize("cards", [
    [CardType.SKIP, CardType.ATTACK],                       # 2 různé
    [CardType.DEFUSE, CardType.DEFUSE],                     # Zneškodni do kombinace nepatří
    [CardType.SKIP, CardType.SKIP, CardType.SKIP, CardType.SKIP],  # 4 karty
    [CardType.SKIP] * 5,                                    # 5 stejných
])
def test_invalid_combos(cards):
    s = ready(make_session())
    s.discard_pile = [c(CardType.SKIP, "d")]
    s.get_player("p0").hand = [c(t, f"x{i}") for i, t in enumerate(cards)]
    s.get_player("p1").hand = [c(CardType.SKIP, "sk")]
    with pytest.raises(GameError):
        start_action(s, s.get_player("p0"), [f"x{i}" for i in range(len(cards))], "p1", "SKIP")
    assert len(s.get_player("p0").hand) == len(cards)


# ---------------------------------------------------------------------------
# Tahy a konec hry
# ---------------------------------------------------------------------------
def test_end_turn_skips_dead_players():
    s = ready(make_session())
    s.get_player("p1").alive = False
    end_turn(s)
    assert s.current_player_id == "p2"


def test_end_turn_finishes_game_with_one_survivor():
    s = ready(make_session(2))
    s.get_player("p0").alive = False
    end_turn(s)
    assert s.status == GameStatus.FINISHED
    assert check_game_end(s).player_id == "p1"


def test_check_game_end_without_winner():
    assert check_game_end(ready(make_session())) is None


def test_player_to_dict_hides_kittens_and_foreign_hand():
    p = Player(player_id="p", name="P", token="t",
               hand=[c(CardType.EXPLODING_KITTEN, "ek"), c(CardType.SKIP, "sk")])
    own = p.to_dict()
    assert [x["id"] for x in own["hand"]] == ["sk"]
    assert "token" not in own
    foreign = p.to_dict(hide_hand=True)
    assert "hand" not in foreign and foreign["hand_size"] == 2


@pytest.mark.parametrize("reverse, expected", [(False, "p3"), (True, "p1")])
def test_turn_passes_to_next_seat_after_explosion(reverse, expected):
    """Dřív po výbuchu hráče na tahu dostal tah první živý hráč v seznamu."""
    s = ready(make_session(4), current="p2")
    s.reverse_direction = reverse
    s.draw_pile.insert(0, c(CardType.EXPLODING_KITTEN, "ek"))
    assert draw_card(s, s.get_player("p2"))["exploded"]
    end_turn(s)
    assert s.current_player_id == expected


def test_next_player_skips_dead_and_wraps_around():
    s = ready(make_session(4), current="p3")
    s.get_player("p0").alive = False
    assert s.get_next_player("p3").player_id == "p1"


def test_cards_are_conserved_through_a_random_game():
    """Žádná karta se nesmí ztratit ani zdvojit (kromě vybuchlých koťátek)."""
    rng = random.Random(42)
    s = make_session(4)
    s.settings.cat_cards = True
    initialize_game(s, rng)
    total = len(all_card_ids(s))
    exploded = 0
    for _ in range(400):
        if s.status != GameStatus.PLAYING:
            break
        p = s.get_player(s.current_player_id)
        if s.pending_choice:
            auto_choice(s, rng)
            continue
        playable = [x for x in p.hand if x.type in (CardType.SKIP, CardType.SHUFFLE, CardType.SEE_FUTURE)]
        if playable and rng.random() < 0.3:
            start_action(s, p, [playable[0].id])
            resolve_action(s, rng=rng)
        else:
            r = draw_card(s, p, rng=rng)
            if r.get("exploded"):
                exploded += 1
            if not r.get("defused"):
                end_turn(s)
        assert len(all_card_ids(s)) + exploded == total
        assert len(set(all_card_ids(s))) == len(all_card_ids(s))


def test_every_card_type_has_existing_image():
    """Každá karta (i kočičí) má obrázek a soubor opravdu existuje."""
    from pathlib import Path

    from app import game_logic

    static = Path(game_logic.__file__).parent / "static"
    for card_type in CardType:
        asset = game_logic.CARD_DEFINITIONS[card_type]["asset_path"]
        assert asset.startswith("/static/"), card_type
        assert (static / asset.removeprefix("/static/")).is_file(), card_type
