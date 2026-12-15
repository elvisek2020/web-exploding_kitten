"""Boti: hráči bez spojení, za které hraje server.

Bot vidí jen to, co by viděl člověk na jeho místě: vlastní ruku, veřejný stav
(počet karet v balíčku a koťátek, odhazovací balíček, počty karet soupeřů)
a vrchní karty, které si sám prohlédl kartou Pohlédni do budoucnosti.
Do balíčku nikdy nenahlíží.

Rozhodování jsou čisté funkce (`decide_*`), `act()` je volán z herního
časovače (game_flow.tick) a tahy provádí přes stejné funkce jako u lidí.
"""
import logging
import random
import secrets
import time
from typing import Any, Dict, List, Optional

from . import config, state
from .game_logic import GameError, kittens_in_deck
from .models import CAT_TYPES, Card, CardType, GameSession, GameStatus, Lobby, Player

logger = logging.getLogger("exploding_kittens")
rng = random.SystemRandom()

BOT_NAMES = ("Robo Ferda", "Robo Bára", "Robo Kuba", "Robo Žofka",
             "Robo Matěj", "Robo Ema", "Robo Vojta", "Robo Líza")

# Jak moc si bot kartu cení (nižší = dá ji pryč dřív). Kočky mají hodnotu podle
# toho, jestli k nim má do páru.
CARD_VALUE = {
    CardType.DEFUSE: 100, CardType.ATTACK: 9, CardType.NOPE: 8, CardType.SKIP: 8,
    CardType.SEE_FUTURE: 6, CardType.REVERSE: 6, CardType.SHUFFLE: 5, CardType.FAVOR: 5,
}
MAX_PLAYS_PER_TURN = 4

# lobby_id -> (situace ve hře, kdy bot zahraje). Bot "přemýšlí" od chvíle,
# kdy se situace změnila, takže hra má lidské tempo.
_due: Dict[str, tuple] = {}


# ---------------------------------------------------------------------------
# Přidání a odebrání
# ---------------------------------------------------------------------------
def _bot_name(lobby: Lobby) -> str:
    used = {p.name for p in lobby.session.players}
    for name in BOT_NAMES:
        if name not in used:
            return name
    n = 1
    while f"Robo {n}" in used:
        n += 1
    return f"Robo {n}"


def add_bot(lobby: Lobby) -> Player:
    """Přidá bota do místnosti. Je zapsaný v registru (kvůli jménům ve zprávách),
    ale nemá token, takže se za něj nikdo nepřihlásí."""
    player_id = secrets.token_hex(16)
    name = _bot_name(lobby)
    state.player_registry[player_id] = {
        "name": name, "token": "", "is_bot": True, "is_super_power": False,
        "lobby_id": lobby.lobby_id, "token_created_at": time.time(),
    }
    bot = Player(player_id=player_id, name=name, token="", ready=True, is_bot=True)
    lobby.session.players.append(bot)
    logger.info("Bot %s added to lobby %s", name, lobby.lobby_id)
    return bot


def release(lobby: Lobby) -> None:
    """Místnost zaniká: uvolní registrace jejích botů."""
    for p in lobby.session.players:
        if p.is_bot:
            state.drop_registration(p.player_id)
    _due.pop(lobby.lobby_id, None)


# ---------------------------------------------------------------------------
# Co bot ví
# ---------------------------------------------------------------------------
def observe(session: GameSession, bot: Player, message: Dict[str, Any]) -> None:
    """Soukromá zpráva pro bota (místo odeslání klientovi)."""
    if message.get("type") == "see_future":
        bot.bot_memory["seen"] = {
            "top": [c["type"] for c in message.get("cards", [])],
            "pile": len(session.draw_pile),
            "shuffles": session.shuffle_count,
        }


def known_top(session: GameSession, bot: Player) -> Optional[CardType]:
    """Vrchní karta, pokud ji bot viděl a balíček se od té doby nezměnil."""
    seen = bot.bot_memory.get("seen")
    if not seen or not seen["top"]:
        return None
    if seen["pile"] != len(session.draw_pile) or seen["shuffles"] != session.shuffle_count:
        return None
    return CardType(seen["top"][0])


def _value(card: Card, hand: List[Card]) -> int:
    if card.type in CAT_TYPES:
        same = sum(1 for c in hand if c.type == card.type)
        return 3 if same >= 2 else 1
    return CARD_VALUE.get(card.type, 4)


def _by_type(hand: List[Card]) -> Dict[CardType, List[Card]]:
    groups: Dict[CardType, List[Card]] = {}
    for c in hand:
        groups.setdefault(c.type, []).append(c)
    return groups


# ---------------------------------------------------------------------------
# Rozhodování (čisté funkce)
# ---------------------------------------------------------------------------
def decide_nope(session: GameSession, bot: Player, rnd: Optional[random.Random] = None) -> Optional[str]:
    """ID karty Nené, pokud ji bot proti čekající akci zahraje. O každém stavu
    akce se rozhoduje jen jednou (jinak by opakované losování Nené vždy zahrálo)."""
    rnd = rnd or rng
    pa = session.pending_action
    nope = next((c for c in bot.hand if c.type == CardType.NOPE), None)
    if not pa or not nope or not bot.alive:
        return None
    key = (pa["id"], pa["nopes"])
    if bot.bot_memory.get("nope_considered") == key:
        return None
    bot.bot_memory["nope_considered"] = key

    cancelled = pa["nopes"] % 2 == 1
    if pa["player_id"] == bot.player_id:
        # Někdo zrušil moji akci -> zrušit jeho Nené
        want, chance = cancelled, 0.7
    else:
        if cancelled:
            return None
        targets_me = pa.get("target_id") == bot.player_id
        nxt = session.get_next_player(pa["player_id"])
        attack_on_me = pa["card_type"] == CardType.ATTACK.value and nxt is not None \
            and nxt.player_id == bot.player_id
        want, chance = targets_me or attack_on_me, (0.75 if targets_me else 0.6)
    return nope.id if want and rnd.random() < chance else None


def decide_choice(session: GameSession, bot: Player, rnd: Optional[random.Random] = None) -> Dict[str, Any]:
    rnd = rnd or rng
    pc = session.pending_choice
    if not pc:
        return {}
    if pc["kind"] == "favor":
        # Dá kartu, které si cení nejméně
        cards = [c for c in bot.hand if c.type != CardType.EXPLODING_KITTEN]
        if not cards:
            return {}
        give = min(cards, key=lambda c: (_value(c, bot.hand), rnd.random()))
        return {"card_id": give.id}
    if pc["kind"] == "defuse":
        # Koťátko nahoru (ohrozí dalšího hráče), kousek pod vrch, nebo kamkoli
        n = len(session.draw_pile)
        r = rnd.random()
        if r < 0.4:
            position = 0
        elif r < 0.7:
            position = min(n, rnd.randint(1, 3))
        else:
            position = rnd.randint(0, n)
        return {"position": position}
    if pc["kind"] == "five":
        # Z odhazovacího balíčku (veřejný) si vezme to nejcennější
        options = [c for c in session.discard_pile if c.id not in pc.get("exclude_ids", [])]
        if not options:
            return {}
        best = max(options, key=lambda c: (_value(c, bot.hand), rnd.random()))
        return {"card_id": best.id}
    return {}


def _steal_move(session: GameSession, bot: Player, groups: Dict[CardType, List[Card]],
                has_defuse: bool, rnd: random.Random) -> Optional[Dict[str, Any]]:
    """Krádež karty: trojice o Zneškodni, pět různých za Zneškodni z odhozených,
    dvojice koček, nebo Tohle si vezmu. Cíl je soupeř s nejvíc kartami."""
    opponents = [p for p in session.players if p.alive and p.player_id != bot.player_id and p.hand]
    if not opponents:
        return None
    target = max(opponents, key=lambda p: (len(p.hand), rnd.random())).player_id

    if not has_defuse:
        for t in CAT_TYPES:
            if len(groups.get(t, [])) >= 3:
                return {"cards": groups[t][:3], "target_id": target, "named_type": CardType.DEFUSE.value}
        if len(bot.hand) >= 6 and any(c.type == CardType.DEFUSE for c in session.discard_pile):
            cheap = sorted((cards[0] for t, cards in groups.items()
                            if t not in (CardType.DEFUSE, CardType.EXPLODING_KITTEN)),
                           key=lambda c: _value(c, bot.hand))
            if len(cheap) >= 5:
                return {"cards": cheap[:5]}
    for t in CAT_TYPES:
        if len(groups.get(t, [])) >= 2:
            return {"cards": groups[t][:2], "target_id": target}
    if groups.get(CardType.FAVOR):
        return {"cards": groups[CardType.FAVOR][:1], "target_id": target}
    return None


def decide_turn(session: GameSession, bot: Player, rnd: Optional[random.Random] = None) -> Dict[str, Any]:
    """Tah bota: {"action": "draw"} nebo {"action": "play", "card_ids": [...],
    "target_id": ..., "named_type": ...}."""
    rnd = rnd or rng
    mem = bot.bot_memory
    draw = {"action": "draw"}
    turns_left = session.pending_turns.get(bot.player_id, 1)
    # Tah trvá, dokud bot nelízne - do té doby se velikost balíčku nemění
    turn_key = (len(session.draw_pile), turns_left)
    if mem.get("turn_key") != turn_key:
        mem["turn_key"] = turn_key
        mem["plays"] = 0
    if mem["plays"] >= MAX_PLAYS_PER_TURN:
        return draw

    def play(move: Dict[str, Any]) -> Dict[str, Any]:
        mem["plays"] += 1
        return {"action": "play", "card_ids": [c.id for c in move["cards"]],
                "target_id": move.get("target_id"), "named_type": move.get("named_type")}

    groups = _by_type(bot.hand)

    def has(card_type: CardType) -> bool:
        return bool(groups.get(card_type))

    has_defuse = has(CardType.DEFUSE)
    n = len(session.draw_pile)
    risk = kittens_in_deck(session) / n if n else 0.0  # počty koťátek jsou veřejné
    top = known_top(session, bot)

    # 1) Ví, že nahoře je koťátko: nelíznout
    if top == CardType.EXPLODING_KITTEN:
        for t in (CardType.ATTACK, CardType.SKIP, CardType.REVERSE, CardType.SHUFFLE):
            if has(t):
                return play({"cards": groups[t][:1]})
        steal = _steal_move(session, bot, groups, has_defuse, rnd)
        if steal and not has_defuse:
            return play(steal)  # třeba si přitáhne něco, čím se ubrání
        return draw

    # 2) Ví, že nahoře koťátko není: líznout (občas ještě něco ukradnout)
    if top is not None:
        steal = _steal_move(session, bot, groups, has_defuse, rnd)
        if steal and rnd.random() < 0.4:
            return play(steal)
        return draw

    # 3) Neví: podle rizika
    if has(CardType.SEE_FUTURE) and risk >= (0.1 if has_defuse else 0.05) and rnd.random() < 0.8:
        return play({"cards": groups[CardType.SEE_FUTURE][:1]})
    if turns_left >= 2 and has(CardType.ATTACK) and rnd.random() < 0.7:
        return play({"cards": groups[CardType.ATTACK][:1]})  # útok vrátit dál
    if risk >= (0.3 if has_defuse else 0.18) and rnd.random() < 0.85:
        for t in (CardType.ATTACK, CardType.SKIP):
            if has(t):
                return play({"cards": groups[t][:1]})
    steal = _steal_move(session, bot, groups, has_defuse, rnd)
    if steal and rnd.random() < 0.35:
        return play(steal)
    return draw


# ---------------------------------------------------------------------------
# Provádění (volá game_flow.tick)
# ---------------------------------------------------------------------------
def _situation(s: GameSession) -> tuple:
    pa, pc = s.pending_action, s.pending_choice
    return (s.current_player_id, s.action_seq, pa["nopes"] if pa else None,
            (pc["kind"], pc["chooser_id"]) if pc else None,
            len(s.draw_pile), len(s.discard_pile), s.pending_turns.get(s.current_player_id))


def _think_seconds(s: GameSession) -> float:
    """Jak dlouho bot „přemýšlí“. Na Nené je jen krátké okno - bot musí stihnout
    zareagovat nejpozději v jeho první polovině."""
    think = max(config.BOT_THINK_SECONDS, 0.0)
    if s.pending_action and config.NOPE_WINDOW_SECONDS > 0:
        think = min(think, config.NOPE_WINDOW_SECONDS / 3)
    return think


def _is_due(lobby: Lobby, now: float) -> bool:
    key = _situation(lobby.session)
    entry = _due.get(lobby.lobby_id)
    if not entry or entry[0] != key:
        think = _think_seconds(lobby.session)
        entry = (key, now + think + (rng.uniform(0, think / 2) if think else 0.0))
        _due[lobby.lobby_id] = entry
    return now >= entry[1]


async def act(lobby: Lobby, now: Optional[float] = None) -> None:
    """Jeden krok botů v místnosti: Nené proti čekající akci, volba, nebo tah."""
    from . import game_flow  # game_flow volá act() - import až tady kvůli cyklu
    now = time.time() if now is None else now
    s = lobby.session
    if s.status != GameStatus.PLAYING:
        _due.pop(lobby.lobby_id, None)
        return
    bots = [p for p in s.players if p.is_bot and p.alive]
    if not bots or not _is_due(lobby, now):
        return

    if s.pending_action:
        for bot in rng.sample(bots, len(bots)):
            card_id = decide_nope(s, bot)
            if card_id:
                await game_flow.play_nope(lobby, bot, card_id)
                return
        return

    if s.pending_choice:
        bot = s.get_player(s.pending_choice["chooser_id"])
        if bot and bot.is_bot:
            try:
                await game_flow.choose(lobby, bot, decide_choice(s, bot))
            except GameError as e:
                logger.warning("Bot choice rejected in lobby %s: %s", lobby.lobby_id, e)
                await game_flow.choose(lobby, None, None, auto=True)
        return

    bot = s.get_player(s.current_player_id)
    if not (bot and bot.is_bot and bot.alive):
        return
    move = decide_turn(s, bot)
    try:
        if move["action"] == "play":
            await game_flow.play_action(lobby, bot, move["card_ids"], move.get("target_id"),
                                        move.get("named_type"))
            return
    except GameError as e:
        # Nemělo by nastat; aby se hra nezasekla, bot radši lízne
        logger.warning("Bot move rejected in lobby %s: %s", lobby.lobby_id, e)
    try:
        await game_flow.draw(lobby, bot)
    except GameError:
        await game_flow.draw(lobby, bot, auto=True)  # prázdný balíček: tah jen skončí
