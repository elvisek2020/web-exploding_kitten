"""Herní pravidla - čistá logika bez sítě (snadno testovatelná).

Průběh akce:
  1. start_action() - hráč zahraje kartu nebo kombinaci; karty jdou na odhazovací
     balíček a akce čeká v `session.pending_action` (okno pro Nené).
  2. play_nope() - kdokoliv během okna zahraje Nené; lichý počet = akce zrušena.
  3. resolve_action() - po uplynutí okna se akce provede (nebo ne).
Některé akce pak čekají na volbu hráče v `session.pending_choice`
(kterou kartu dát, kam vrátit koťátko, co vzít z odhazovacího balíčku),
kterou řeší resolve_choice() nebo po vypršení času auto_choice().
"""
import json
import logging
import random
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import CAT_TYPES, Card, CardType, GameSession, GameStatus, Player

logger = logging.getLogger("exploding_kittens.game")

ASSETS = "/static/cards/placeholder"
CAT_ASSETS = "/static/cards/cats"  # obrázky kočičích karet (222x340, originály v _docs/originaly-karet)
CAT_DESCRIPTION = ("Kočičí karta – sama nic nedělá. Zahraj 2 nebo 3 stejné karty, "
                   "nebo 5 různých jako kombinaci.")

CARD_DEFINITIONS = {
    CardType.EXPLODING_KITTEN: {
        "title": "Výbušné koťátko",
        "description": "Pokud si ho lízneš a nemáš Zneškodni, vypadáváš ze hry.",
        "asset_path": f"{ASSETS}/exploding_kitten.png", "icon": "💣",
    },
    CardType.DEFUSE: {
        "title": "Zneškodni",
        "description": "Zachrání tě před Výbušným koťátkem. Koťátko pak tajně vrátíš do balíčku, kam chceš.",
        "asset_path": f"{ASSETS}/defuse.png", "icon": "🧯",
    },
    CardType.SKIP: {
        "title": "Přeskoč",
        "description": "Ukončíš jeden tah bez lízání.",
        "asset_path": f"{ASSETS}/skip.png", "icon": "⏭️",
    },
    CardType.ATTACK: {
        "title": "Zaútoč",
        "description": "Ukončíš tah bez lízání a další hráč musí odehrát víc tahů (kolik, určují pravidla místnosti).",
        "asset_path": f"{ASSETS}/attack.png", "icon": "⚔️",
    },
    CardType.SHUFFLE: {
        "title": "Zamíchej",
        "description": "Zamíchá dobírací balíček.",
        "asset_path": f"{ASSETS}/shuffle.png", "icon": "🔀",
    },
    CardType.SEE_FUTURE: {
        "title": "Pohlédni do budoucnosti",
        "description": "Podíváš se na 3 vrchní karty balíčku.",
        "asset_path": f"{ASSETS}/see_future.png", "icon": "🔮",
    },
    CardType.FAVOR: {
        "title": "Tohle si vezmu",
        "description": "Vybraný hráč ti musí dát jednu kartu – sám si vybere kterou.",
        "asset_path": f"{ASSETS}/favor.png", "icon": "🤲",
    },
    CardType.NOPE: {
        "title": "Nené",
        "description": "Zruší akci, kterou někdo právě zahrál. Hraje se během odpočtu – i na jiné Nené.",
        "asset_path": f"{ASSETS}/nope.png", "icon": "🙅",
    },
    CardType.REVERSE: {
        "title": "Změna směru",
        "description": "Otočí směr hry a ukončí tvůj tah bez lízání.",
        "asset_path": f"{ASSETS}/reverse.png", "icon": "🔄",
    },
    CardType.CAT_MOUREK: {"title": "Kocour Mourek", "description": CAT_DESCRIPTION,
                          "asset_path": f"{CAT_ASSETS}/mourek.png", "icon": "🐯"},
    CardType.CAT_MICKA: {"title": "Kočka Micka", "description": CAT_DESCRIPTION,
                         "asset_path": f"{CAT_ASSETS}/micka.png", "icon": "😺"},
    CardType.CAT_SMUDLA: {"title": "Kocour Šmudla", "description": CAT_DESCRIPTION,
                          "asset_path": f"{CAT_ASSETS}/smudla.png", "icon": "🐈‍⬛"},
    CardType.CAT_PACKA: {"title": "Kočka Packa", "description": CAT_DESCRIPTION,
                         "asset_path": f"{CAT_ASSETS}/packa.png", "icon": "🐾"},
    CardType.CAT_FOUSEK: {"title": "Kocour Fousek", "description": CAT_DESCRIPTION,
                          "asset_path": f"{CAT_ASSETS}/fousek.png", "icon": "😼"},
}

# Karty, které se hrají samostatně jako akce
ACTION_CARDS = {CardType.SKIP, CardType.ATTACK, CardType.SHUFFLE,
                CardType.SEE_FUTURE, CardType.FAVOR, CardType.REVERSE}
# Akce, po kterých hráčův tah končí
TURN_ENDING = {CardType.SKIP, CardType.ATTACK, CardType.REVERSE}
CAT_CARDS_PER_TYPE = 4
DECKS_DIR = Path(__file__).parent / "data" / "decks"


class GameError(Exception):
    """Neplatný tah - zpráva se pošle hráči."""


# ---------------------------------------------------------------------------
# Balíček a start hry
# ---------------------------------------------------------------------------
def load_deck_config(deck_id: str = "base") -> Dict[str, Any]:
    # Cesta nezávislá na pracovním adresáři; deck_id jen jako bezpečný název souboru
    deck_path = DECKS_DIR / f"{deck_id}.json"
    if re.fullmatch(r"[A-Za-z0-9_-]+", deck_id) and deck_path.is_file():
        with open(deck_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {
        "id": "base", "name": "Base MVP",
        "assets_root": ASSETS,
        "cards": [
            {"type": "SKIP", "count": 8}, {"type": "ATTACK", "count": 8},
            {"type": "SHUFFLE", "count": 8}, {"type": "SEE_FUTURE", "count": 8},
            {"type": "FAVOR", "count": 7}, {"type": "NOPE", "count": 7},
            {"type": "REVERSE", "count": 6},
        ],
    }


def create_card(card_type: CardType, card_id: Optional[str] = None) -> Card:
    if card_id is None:
        card_id = uuid.uuid4().hex[:8]
    d = CARD_DEFINITIONS[card_type]
    return Card(id=card_id, type=card_type, title=d["title"], description=d["description"],
                asset_path=d["asset_path"], icon=d["icon"])


def kitten_count(num_players: int, settings) -> int:
    return num_players if settings.hard_mode else num_players - 1


def create_deck(deck_config: Dict[str, Any], num_players: int, settings=None,
                rng: random.Random = random) -> List[Card]:
    """Balíček bez Výbušných koťátek (ta se přidávají až po rozdání)."""
    from .models import RoomSettings
    settings = settings or RoomSettings()
    deck = []
    for spec in deck_config["cards"]:
        ct = CardType(spec["type"])
        if ct in (CardType.DEFUSE, CardType.EXPLODING_KITTEN):
            continue
        if ct == CardType.REVERSE and not settings.include_reverse:
            continue
        deck += [create_card(ct) for _ in range(spec["count"])]
    if settings.cat_cards:
        for ct in CAT_TYPES:
            deck += [create_card(ct) for _ in range(CAT_CARDS_PER_TYPE)]
    deck += [create_card(CardType.DEFUSE) for _ in range(num_players - 1)]
    rng.shuffle(deck)
    return deck


def initialize_game(session: GameSession, rng: random.Random = random) -> None:
    num_players = len(session.players)
    if num_players < 2 or num_players > 5:
        return

    deck = create_deck(load_deck_config(), num_players, session.settings, rng)
    for player in session.players:
        player.hand = [deck.pop() for _ in range(7)] + [create_card(CardType.DEFUSE)]
        player.alive = True
        player.ready = False
        player.bot_memory = {}
    deck += [create_card(CardType.EXPLODING_KITTEN)
             for _ in range(kitten_count(num_players, session.settings))]
    rng.shuffle(deck)

    session.draw_pile = deck
    session.shuffle_count += 1
    session.discard_pile = []
    session.reverse_direction = False
    session.pending_action = None
    session.pending_choice = None
    session.turn_deadline = None
    session.turn_paused_remaining = None
    session.winner_id = None
    # Začínající hráč se losuje (dřív začínal vždy zakladatel místnosti)
    session.current_player_id = rng.choice(session.players).player_id
    session.pending_turns = {session.current_player_id: 1}
    session.status = GameStatus.PLAYING
    logger.info("Game initialized with %d players", num_players)


def kittens_in_deck(session: GameSession) -> int:
    return sum(1 for c in session.draw_pile if c.type == CardType.EXPLODING_KITTEN)


# ---------------------------------------------------------------------------
# Pomocné funkce
# ---------------------------------------------------------------------------
def _require_playing(session: GameSession, player: Optional[Player]) -> Player:
    if session.status != GameStatus.PLAYING:
        raise GameError("Hra neprobíhá")
    if not player:
        raise GameError("Sleduješ hru, nehraješ")
    if not player.alive:
        raise GameError("Hráč není aktivní")
    return player


def _require_turn(session: GameSession, player: Optional[Player]) -> Player:
    player = _require_playing(session, player)
    if session.current_player_id != player.player_id:
        raise GameError("Není váš tah")
    if session.pending_choice:
        raise GameError("Čeká se na volbu hráče")
    if session.pending_action:
        raise GameError("Počkej, až se vyhodnotí zahraná karta")
    return player


def _validate_target(session: GameSession, player: Player, target_id: Optional[str]) -> Player:
    if not target_id:
        raise GameError("Vyber hráče")
    if target_id == player.player_id:
        raise GameError("Kartu si nemůžeš vzít sám od sebe")
    target = session.get_player(target_id)
    if not target or not target.alive:
        raise GameError("Neplatný cíl")
    if not target.hand:
        raise GameError("Hráč nemá žádné karty")
    return target


def _public_card(card: Card, i: int) -> Dict[str, Any]:
    """Karta k ukázání bez jejího ID (ID karet v balíčku zůstávají na serveru)."""
    d = card.to_dict()
    d["id"] = f"view_{i}"
    return d


def _move_card(source: Player, dest: Optional[Player], card: Card) -> None:
    source.hand.remove(card)
    if dest:
        dest.hand.append(card)


# ---------------------------------------------------------------------------
# Zahrání karty / kombinace
# ---------------------------------------------------------------------------
def start_action(session: GameSession, player: Optional[Player], card_ids: List[str],
                 target_id: Optional[str] = None, named_type: Optional[str] = None,
                 now: float = 0.0, window: float = 0.0) -> Dict[str, Any]:
    player = _require_turn(session, player)
    if not card_ids or not all(isinstance(c, str) for c in card_ids) or len(set(card_ids)) != len(card_ids):
        raise GameError("Neplatný výběr karet")
    by_id = {c.id: c for c in player.hand}
    if any(cid not in by_id for cid in card_ids):
        raise GameError("Karta není v ruce")
    cards = [by_id[cid] for cid in card_ids]
    types = [c.type for c in cards]
    named: Optional[CardType] = None

    if len(cards) == 1:
        ct = types[0]
        if ct == CardType.DEFUSE:
            raise GameError("Zneškodni se použije samo, když lízneš Výbušné koťátko")
        if ct == CardType.NOPE:
            raise GameError("Není žádná akce k zrušení")
        if ct in CAT_TYPES:
            raise GameError("Kočičí karta se hraje jen v kombinaci (2 nebo 3 stejné, 5 různých)")
        if ct not in ACTION_CARDS:
            raise GameError("Tuto kartu nelze zahrát")
        kind = "card"
        if ct == CardType.FAVOR:
            _validate_target(session, player, target_id)
        else:
            target_id = None
    elif len(cards) in (2, 3):
        if len(set(types)) != 1 or types[0] in (CardType.DEFUSE, CardType.EXPLODING_KITTEN):
            raise GameError("Kombinace 2 nebo 3 karet musí mít stejné karty (ne Zneškodni)")
        kind = "pair" if len(cards) == 2 else "triple"
        _validate_target(session, player, target_id)
        if kind == "triple":
            try:
                named = CardType(named_type)
            except ValueError:
                raise GameError("Vyber, jakou kartu chceš")
            if named == CardType.EXPLODING_KITTEN:
                raise GameError("Výbušné koťátko si vyžádat nelze")
    elif len(cards) == 5:
        if len(set(types)) != 5 or CardType.EXPLODING_KITTEN in types:
            raise GameError("Kombinace 5 karet musí mít 5 různých karet")
        if not session.discard_pile:
            raise GameError("Odhazovací balíček je prázdný")
        kind = "five"
        target_id = None
    else:
        raise GameError("Kombinace je 2 nebo 3 stejné karty, nebo 5 různých")

    for card in cards:
        player.hand.remove(card)
        session.discard_pile.append(card)

    session.action_seq += 1
    session.pending_action = {
        "id": session.action_seq,
        "player_id": player.player_id,
        "kind": kind,
        "card_type": types[0].value if kind == "card" else "COMBO",
        "card_types": [t.value for t in types],
        "card_ids": list(card_ids),
        "target_id": target_id,
        "named_type": named.value if named else None,
        "nopes": 0,
        "nope_by": [],
        "deadline": now + max(window, 0),
    }
    logger.debug("Player %s started %s %s", player.name, kind, types[0].value)
    return session.pending_action


def play_nope(session: GameSession, player: Optional[Player], card_id: str,
              now: float = 0.0, window: float = 0.0) -> Dict[str, Any]:
    player = _require_playing(session, player)
    pa = session.pending_action
    if not pa:
        raise GameError("Není žádná akce k zrušení")
    card = next((c for c in player.hand if c.id == card_id), None)
    if not card:
        raise GameError("Karta není v ruce")
    if card.type != CardType.NOPE:
        raise GameError("To není karta Nené")
    player.hand.remove(card)
    session.discard_pile.append(card)
    pa["nopes"] += 1
    pa["nope_by"].append(player.player_id)
    # Na Nené lze odpovědět dalším Nené - okno se prodlužuje
    pa["deadline"] = now + max(window, 0)
    return {"cancelled": pa["nopes"] % 2 == 1, "nopes": pa["nopes"]}


def _attack_turns(mode: str, current_turns: int) -> int:
    if mode == "classic":
        return 2
    if mode == "official":
        return 2 if current_turns <= 1 else current_turns + 2
    return current_turns + 1  # plus1


def resolve_action(session: GameSession, now: float = 0.0, choice_seconds: float = 20.0,
                   rng: random.Random = random) -> Dict[str, Any]:
    """Provede (nebo kvůli Nené zahodí) čekající akci. Vrací popis výsledku:
    public    - co se smí ukázat všem
    private   - player_id -> seznam soukromých zpráv
    turn_ended - tah hráče skončil
    """
    pa = session.pending_action
    session.pending_action = None
    out: Dict[str, Any] = {"action": pa, "public": {}, "private": {}, "turn_ended": False}
    if not pa:
        return out
    cancelled = pa["nopes"] % 2 == 1
    out["public"]["cancelled"] = cancelled
    actor = session.get_player(pa["player_id"])
    if cancelled or not actor or not actor.alive or session.status != GameStatus.PLAYING:
        return out

    kind = pa["kind"]
    target = session.get_player(pa.get("target_id"))

    def private(pid: str, msg: Dict[str, Any]) -> None:
        out["private"].setdefault(pid, []).append(msg)

    if kind == "card":
        ct = CardType(pa["card_type"])
        if ct == CardType.SKIP:
            end_turn(session)
            out["turn_ended"] = True
        elif ct == CardType.ATTACK:
            cur_turns = session.pending_turns.get(actor.player_id, 1)
            session.pending_turns[actor.player_id] = 0
            nxt = session.get_next_player(actor.player_id)
            if nxt and nxt.player_id != actor.player_id:
                new_turns = _attack_turns(session.settings.attack_mode, cur_turns)
                session.pending_turns[nxt.player_id] = new_turns
                out["public"]["turns"] = new_turns
                out["public"]["next_player_id"] = nxt.player_id
            end_turn(session, force=True)
            out["turn_ended"] = True
        elif ct == CardType.SHUFFLE:
            rng.shuffle(session.draw_pile)
            session.shuffle_count += 1
        elif ct == CardType.SEE_FUTURE:
            top = session.draw_pile[:3]
            private(actor.player_id, {"type": "see_future",
                                      "cards": [_public_card(c, i) for i, c in enumerate(top)]})
        elif ct == CardType.FAVOR:
            if target and target.alive and target.hand:
                if len(target.hand) == 1:
                    card = target.hand[0]
                    _move_card(target, actor, card)
                    _record_transfer(out, target, actor, card, "favor")
                else:
                    session.pending_choice = {
                        "kind": "favor", "chooser_id": target.player_id,
                        "beneficiary_id": actor.player_id, "deadline": now + choice_seconds,
                    }
            else:
                out["public"]["missed"] = True
        elif ct == CardType.REVERSE:
            session.reverse_direction = not session.reverse_direction
            out["public"]["reverse_direction"] = session.reverse_direction
            end_turn(session)
            out["turn_ended"] = True

    elif kind == "pair":
        options = [c for c in (target.hand if target and target.alive else [])
                   if c.type != CardType.EXPLODING_KITTEN]
        if options:
            card = rng.choice(options)
            _move_card(target, actor, card)
            _record_transfer(out, target, actor, card, "pair")
        else:
            out["public"]["missed"] = True

    elif kind == "triple":
        named = CardType(pa["named_type"])
        card = next((c for c in (target.hand if target and target.alive else []) if c.type == named), None)
        if card:
            _move_card(target, actor, card)
            _record_transfer(out, target, actor, card, "triple")
            out["public"]["hit"] = True
        else:
            out["public"]["missed"] = True

    elif kind == "five":
        options = _five_options(session, pa["card_ids"])
        if options:
            session.pending_choice = {
                "kind": "five", "chooser_id": actor.player_id,
                "exclude_ids": list(pa["card_ids"]), "deadline": now + choice_seconds,
            }
        else:
            out["public"]["missed"] = True

    return out


def _record_transfer(out: Dict[str, Any], source: Player, dest: Player, card: Card, reason: str) -> None:
    out["private"].setdefault(dest.player_id, []).append(
        {"type": "card_received", "card": card.to_dict(), "from_name": source.name, "reason": reason})
    out["private"].setdefault(source.player_id, []).append(
        {"type": "card_lost", "card": card.to_dict(), "to_name": dest.name, "reason": reason})
    out["public"]["transfer"] = {"from_id": source.player_id, "to_id": dest.player_id}


def _five_options(session: GameSession, exclude_ids: List[str]) -> List[Card]:
    return [c for c in session.discard_pile if c.id not in exclude_ids]


# ---------------------------------------------------------------------------
# Lízání
# ---------------------------------------------------------------------------
def draw_card(session: GameSession, player: Optional[Player], now: float = 0.0,
              choice_seconds: float = 20.0, rng: random.Random = random) -> Dict[str, Any]:
    """Lízne kartu. Výsledek:
    {"card": Card}                    - normální líznutí (tah pak končí)
    {"card": Card, "exploded": True}  - výbuch, hráč vypadává
    {"defused": True}                 - zneškodněno, čeká se na vrácení koťátka
    {"empty": True}                   - není co líznout
    """
    player = _require_turn(session, player)
    if not session.draw_pile:
        if not session.discard_pile:
            return {"empty": True}
        session.draw_pile = session.discard_pile
        session.discard_pile = []
        rng.shuffle(session.draw_pile)
        session.shuffle_count += 1

    card = session.draw_pile.pop(0)
    if card.type == CardType.EXPLODING_KITTEN:
        defuse = next((c for c in player.hand if c.type == CardType.DEFUSE), None)
        if defuse:
            player.hand.remove(defuse)
            session.discard_pile.append(defuse)
            session.pending_choice = {
                "kind": "defuse", "chooser_id": player.player_id,
                "card": card, "deadline": now + choice_seconds,
            }
            logger.info("Player %s defused Exploding Kitten", player.name)
            return {"defused": True}
        player.alive = False
        session.pending_turns.pop(player.player_id, None)
        logger.info("Player %s died from Exploding Kitten", player.name)
        return {"card": card, "exploded": True}

    player.hand.append(card)
    return {"card": card}


# ---------------------------------------------------------------------------
# Volby hráčů
# ---------------------------------------------------------------------------
def choice_options(session: GameSession) -> Dict[str, Any]:
    """Soukromé informace pro hráče, který vybírá."""
    pc = session.pending_choice
    if not pc:
        return {}
    if pc["kind"] == "defuse":
        return {"max_position": len(session.draw_pile)}
    if pc["kind"] == "five":
        return {"cards": [c.to_dict() for c in _five_options(session, pc["exclude_ids"])]}
    if pc["kind"] == "favor":
        beneficiary = session.get_player(pc["beneficiary_id"])
        return {"beneficiary_name": beneficiary.name if beneficiary else ""}
    return {}


def resolve_choice(session: GameSession, player: Optional[Player], data: Dict[str, Any],
                   rng: random.Random = random) -> Dict[str, Any]:
    pc = session.pending_choice
    if session.status != GameStatus.PLAYING or not pc:
        raise GameError("Teď se nic nevybírá")
    if not player or pc["chooser_id"] != player.player_id:
        raise GameError("Teď vybírá jiný hráč")
    out: Dict[str, Any] = {"kind": pc["kind"], "public": {}, "private": {}, "turn_ended": False}

    if pc["kind"] == "favor":
        card = next((c for c in player.hand if c.id == data.get("card_id")), None)
        if not card or card.type == CardType.EXPLODING_KITTEN:
            raise GameError("Vyber kartu ze své ruky")
        beneficiary = session.get_player(pc["beneficiary_id"])
        session.pending_choice = None
        if beneficiary and beneficiary.alive:
            _move_card(player, beneficiary, card)
            _record_transfer(out, player, beneficiary, card, "favor")
        return out

    if pc["kind"] == "defuse":
        position = data.get("position")
        if not isinstance(position, int) or isinstance(position, bool) \
                or not 0 <= position <= len(session.draw_pile):
            raise GameError("Neplatná pozice v balíčku")
        session.draw_pile.insert(position, pc["card"])
        session.pending_choice = None
        out["private"][player.player_id] = [{
            "type": "kitten_placed", "position": position, "pile_size": len(session.draw_pile),
        }]
        end_turn(session)
        out["turn_ended"] = True
        return out

    if pc["kind"] == "five":
        options = _five_options(session, pc["exclude_ids"])
        card = next((c for c in options if c.id == data.get("card_id")), None)
        if not card:
            raise GameError("Vyber kartu z odhazovacího balíčku")
        session.discard_pile.remove(card)
        player.hand.append(card)
        session.pending_choice = None
        out["public"]["card"] = card.to_dict()  # odhazovací balíček je veřejný
        out["private"][player.player_id] = [{"type": "card_received", "card": card.to_dict(),
                                             "from_name": "odhazovací balíček", "reason": "five"}]
        return out

    raise GameError("Neznámá volba")


def auto_choice_data(session: GameSession, rng: random.Random = random) -> Dict[str, Any]:
    """Náhodná volba, když hráč nestihl vybrat (nebo odešel)."""
    pc = session.pending_choice
    if not pc:
        return {}
    chooser = session.get_player(pc["chooser_id"])
    if pc["kind"] == "favor":
        options = [c for c in (chooser.hand if chooser else []) if c.type != CardType.EXPLODING_KITTEN]
        return {"card_id": rng.choice(options).id} if options else {}
    if pc["kind"] == "defuse":
        return {"position": rng.randint(0, len(session.draw_pile))}
    if pc["kind"] == "five":
        options = _five_options(session, pc["exclude_ids"])
        return {"card_id": rng.choice(options).id} if options else {}
    return {}


def auto_choice(session: GameSession, rng: random.Random = random) -> Dict[str, Any]:
    pc = session.pending_choice
    if not pc:
        return {}
    data = auto_choice_data(session, rng)
    chooser = session.get_player(pc["chooser_id"])
    if not data or not chooser:
        # Není z čeho vybírat (nebo hráč zmizel) - volba se zruší
        if pc["kind"] == "defuse":
            session.draw_pile.insert(rng.randint(0, len(session.draw_pile)), pc["card"])
        session.pending_choice = None
        return {"kind": pc["kind"], "public": {}, "private": {}, "turn_ended": False}
    out = resolve_choice(session, chooser, data, rng)
    out["auto"] = True
    return out


# ---------------------------------------------------------------------------
# Tahy a konec hry
# ---------------------------------------------------------------------------
def end_turn(session: GameSession, force: bool = False) -> None:
    current = session.get_player(session.current_player_id)
    if not current:
        return

    if not force and session.current_player_id in session.pending_turns:
        session.pending_turns[session.current_player_id] = max(
            0, session.pending_turns[session.current_player_id] - 1)

    if (not force and current.alive
            and session.pending_turns.get(session.current_player_id, 0) > 0):
        return

    if not current.alive:
        session.pending_turns.pop(session.current_player_id, None)

    nxt = session.get_next_player(session.current_player_id)
    if nxt:
        session.current_player_id = nxt.player_id
        if session.pending_turns.get(nxt.player_id, 0) == 0:
            session.pending_turns[nxt.player_id] = 1

    if len(session.get_alive_players()) <= 1:
        session.status = GameStatus.FINISHED


def check_game_end(session: GameSession) -> Optional[Player]:
    alive = session.get_alive_players()
    return alive[0] if len(alive) == 1 else None
