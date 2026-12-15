from typing import List, Optional, Dict, Any
from dataclasses import dataclass, field
from enum import Enum
import time


class GameStatus(str, Enum):
    WAITING = "waiting"
    PLAYING = "playing"
    FINISHED = "finished"


class CardType(str, Enum):
    EXPLODING_KITTEN = "EXPLODING_KITTEN"
    DEFUSE = "DEFUSE"
    SKIP = "SKIP"
    ATTACK = "ATTACK"
    SHUFFLE = "SHUFFLE"
    SEE_FUTURE = "SEE_FUTURE"
    FAVOR = "FAVOR"
    NOPE = "NOPE"
    REVERSE = "REVERSE"
    # Kočičí karty - samy nic nedělají, hrají se v kombinacích
    CAT_MOUREK = "CAT_MOUREK"
    CAT_MICKA = "CAT_MICKA"
    CAT_SMUDLA = "CAT_SMUDLA"
    CAT_PACKA = "CAT_PACKA"
    CAT_FOUSEK = "CAT_FOUSEK"


CAT_TYPES = (
    CardType.CAT_MOUREK, CardType.CAT_MICKA, CardType.CAT_SMUDLA,
    CardType.CAT_PACKA, CardType.CAT_FOUSEK,
)

# Řetězení karty Zaútoč:
#   plus1    - další hráč odehraje o tah víc, než měl útočník (výchozí, původní chování)
#   official - 2 tahy; napadený, který zaútočí dál, předá zbývající tahy + 2
#   classic  - vždy přesně 2 tahy, nic se nesčítá
ATTACK_MODES = ("plus1", "official", "classic")
TURN_TIME_OPTIONS = (0, 30, 60, 90, 120)


@dataclass
class Card:
    id: str
    type: CardType
    title: str
    description: str
    asset_path: str
    icon: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type.value,
            "title": self.title,
            "description": self.description,
            "asset_path": self.asset_path,
            "icon": self.icon,
        }


@dataclass
class Player:
    player_id: str
    name: str
    token: str
    hand: List[Card] = field(default_factory=list)
    alive: bool = True
    ready: bool = False
    is_super_power: bool = False
    connected: bool = True
    is_bot: bool = False
    # Co bot ví z vlastních karet Pohlédni do budoucnosti (klientům se neposílá)
    bot_memory: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self, hide_hand: bool = False, reveal_admin: bool = False) -> Dict[str, Any]:
        result = {
            "player_id": self.player_id,
            "name": self.name,
            "alive": self.alive,
            "ready": self.ready,
            "hand_size": len(self.hand),
            # Příznak admina vidí jen hráč sám o sobě, případně jiný admin
            "is_super_power": self.is_super_power if reveal_admin else False,
            "connected": self.connected,
            "is_bot": self.is_bot,
        }
        if not hide_hand:
            # Výbušné koťátko se v ruce nikdy nezobrazuje
            result["hand"] = [card.to_dict() for card in self.hand if card.type != CardType.EXPLODING_KITTEN]
        return result


@dataclass
class RoomSettings:
    """Pravidla místnosti - mění je zakladatel, dokud hra neběží."""
    attack_mode: str = "plus1"
    include_reverse: bool = True
    cat_cards: bool = True
    hard_mode: bool = False  # koťátek je tolik, kolik hráčů (jinak o jedno méně)
    turn_seconds: int = 60

    def to_dict(self) -> Dict[str, Any]:
        return {
            "attack_mode": self.attack_mode,
            "include_reverse": self.include_reverse,
            "cat_cards": self.cat_cards,
            "hard_mode": self.hard_mode,
            "turn_seconds": self.turn_seconds,
        }

    def update(self, data: Dict[str, Any]) -> None:
        """Bezpečná změna z dat od klienta - neplatné hodnoty se ignorují."""
        if data.get("attack_mode") in ATTACK_MODES:
            self.attack_mode = data["attack_mode"]
        for key in ("include_reverse", "cat_cards", "hard_mode"):
            if isinstance(data.get(key), bool):
                setattr(self, key, data[key])
        seconds = data.get("turn_seconds")
        if isinstance(seconds, int) and not isinstance(seconds, bool) and seconds in TURN_TIME_OPTIONS:
            self.turn_seconds = seconds


@dataclass
class GameSession:
    status: GameStatus = GameStatus.WAITING
    players: List[Player] = field(default_factory=list)
    draw_pile: List[Card] = field(default_factory=list)
    discard_pile: List[Card] = field(default_factory=list)
    current_player_id: Optional[str] = None
    pending_turns: Dict[str, int] = field(default_factory=dict)
    reverse_direction: bool = False  # False = dopředu, True = dozadu
    settings: RoomSettings = field(default_factory=RoomSettings)
    # Zahraná akce čekající na okno pro Nené (ještě se neprovedla)
    pending_action: Optional[Dict[str, Any]] = None
    # Čeká se na volbu hráče (Tohle si vezmu, Zneškodni, kombinace 5 karet)
    pending_choice: Optional[Dict[str, Any]] = None
    # Časový limit tahu (unix čas); při čekající akci/volbě je pozastavený
    turn_deadline: Optional[float] = None
    turn_paused_remaining: Optional[float] = None
    action_seq: int = 0
    winner_id: Optional[str] = None
    # Kolikrát se balíček zamíchal (veřejné) - bot podle toho pozná, že už neplatí,
    # co viděl kartou Pohlédni do budoucnosti
    shuffle_count: int = 0

    def get_player(self, player_id: Optional[str]) -> Optional[Player]:
        for player in self.players:
            if player.player_id == player_id:
                return player
        return None

    def get_alive_players(self) -> List[Player]:
        return [p for p in self.players if p.alive]

    def get_next_player(self, current_id: str) -> Optional[Player]:
        """Další živý hráč ve směru hry.

        Počítá se z pořadí všech hráčů (i mrtvých), takže když hráč na tahu
        právě vypadl, tah dostane ten, kdo sedí za ním - ne první živý hráč."""
        alive = self.get_alive_players()
        if not alive:
            return None
        ids = [p.player_id for p in self.players]
        if current_id not in ids:
            return alive[0]
        step = -1 if self.reverse_direction else 1
        idx = ids.index(current_id)
        for offset in range(1, len(self.players) + 1):
            candidate = self.players[(idx + step * offset) % len(self.players)]
            if candidate.alive:
                return candidate
        return None


@dataclass
class Lobby:
    lobby_id: str
    name: str
    session: GameSession = field(default_factory=GameSession)
    owner_id: str = ""  # zakladatel - smí měnit pravidla místnosti
    spectators: List[str] = field(default_factory=list)  # player_id diváků
    creator_ip: str = ""  # pro limit místností na jednu IP
    created_at: float = field(default_factory=time.time)
    last_activity: float = field(default_factory=time.time)

    def member_ids(self) -> List[str]:
        return [p.player_id for p in self.session.players] + list(self.spectators)

    def human_ids(self) -> List[str]:
        """Lidé v místnosti (hráči i diváci) - bez botů místnost zaniká."""
        return [p.player_id for p in self.session.players if not p.is_bot] + list(self.spectators)
