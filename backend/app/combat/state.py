"""Combat state: a plain dataclass tree that converts to and from JSON-safe dicts.

Everything the engine needs to resume a fight lives in ``CombatState`` (including the enemy move
data and the not-yet-spawned waves), so a stored ``combat_sessions.state_json`` is self-contained
and later content edits cannot change the outcome of a fight already in progress.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any, Optional, Union

STATUS_ACTIVE = "active"
STATUS_WON = "won"
STATUS_LOST = "lost"

SIDE_PLAYER = "player"
SIDE_ENEMY = "enemy"


@dataclass
class Stats:
    """Base stats. Chances are fractions in [0, 1]; ``crit_damage`` is a multiplier.

    The second group are affix stats, resolved through hooks in ``app.combat.affixes``.
    """

    max_hp: int = 100
    attack: float = 10
    armor: float = 0
    crit_chance: float = 0.05
    crit_damage: float = 1.5
    dodge: float = 0.0
    initiative: int = 10
    # Affix stats
    armor_pierce: float = 0  # flat armor ignored on the target
    bleed: float = 0  # chance to apply a bleed DoT on a landed hit
    block_chance: float = 0  # chance to halve an incoming hit
    hp_regen: int = 0  # flat heal at the end of each round
    counterattack: float = 0  # chance to strike back (half power) after being hit
    lifesteal: float = 0  # fraction of damage dealt healed back
    thorns: float = 0  # fraction of damage taken reflected to the attacker

    @classmethod
    def from_dict(cls, data: dict) -> "Stats":
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"unknown stat(s): {sorted(unknown)}")
        stats = cls(**data)
        if stats.max_hp <= 0:
            raise ValueError("max_hp must be positive")
        return stats


@dataclass
class StatusEffect:
    """A timed effect. ``turns`` counts down at the end of each round; -1 means it lasts until
    removed explicitly (defend, smoke) or for the rest of the fight (boss enrage)."""

    kind: str
    turns: int = -1
    magnitude: float = 0
    source: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> "StatusEffect":
        return cls(**data)


@dataclass
class Move:
    """An enemy move. ``power`` scales attack (0 = no attack), ``hits`` repeats it.

    ``telegraph`` (0-2) is how many enemy turns ahead the move is announced in
    ``CombatState.telegraphs``. ``target_effect`` is applied to the target on each landed hit;
    ``self_effect`` is applied to the user. Effects are ``StatusEffect`` dicts.
    """

    id: str
    name: str
    power: float = 1.0
    hits: int = 1
    telegraph: int = 0
    target_effect: Optional[dict] = None
    self_effect: Optional[dict] = None

    @classmethod
    def from_dict(cls, data: dict) -> "Move":
        return cls(**data)


@dataclass
class Phase:
    """A boss phase, entered once the boss falls to ``hp_below`` x max_hp or lower."""

    name: str
    hp_below: float
    pattern: list[str]
    on_enter: Optional[dict] = None  # StatusEffect dict applied to the boss

    @classmethod
    def from_dict(cls, data: dict) -> "Phase":
        return cls(**data)


@dataclass
class Combatant:
    id: str
    name: str
    side: str
    stats: Stats
    hp: int
    effects: list[StatusEffect] = field(default_factory=list)
    template_id: str = ""
    is_boss: bool = False
    dead: bool = False
    moves: dict[str, Move] = field(default_factory=dict)
    pattern: list[str] = field(default_factory=list)
    pattern_index: int = 0
    phases: list[Phase] = field(default_factory=list)
    phase_index: int = 0  # number of phases entered so far (0 = base pattern)

    @property
    def alive(self) -> bool:
        return not self.dead and self.hp > 0

    def has_effect(self, kind: str) -> bool:
        return any(e.kind == kind for e in self.effects)

    def effect_total(self, kind: str) -> float:
        return sum(e.magnitude for e in self.effects if e.kind == kind)

    def remove_effects(self, kind: str) -> None:
        self.effects = [e for e in self.effects if e.kind != kind]

    @classmethod
    def from_dict(cls, data: dict) -> "Combatant":
        d = dict(data)
        d["stats"] = Stats.from_dict(d["stats"])
        d["effects"] = [StatusEffect.from_dict(e) for e in d.get("effects", [])]
        d["moves"] = {k: Move.from_dict(m) for k, m in d.get("moves", {}).items()}
        d["phases"] = [Phase.from_dict(p) for p in d.get("phases", [])]
        return cls(**d)


@dataclass
class Telegraph:
    """An announced upcoming enemy move. ``turns_until`` = 1 means the enemy's next action."""

    source_id: str
    source_name: str
    move_id: str
    move_name: str
    turns_until: int

    @classmethod
    def from_dict(cls, data: dict) -> "Telegraph":
        return cls(**data)


@dataclass
class CombatState:
    encounter_id: str
    kind: str  # "skirmish" | "boss"
    seed: Union[int, str]
    player: Combatant
    enemies: list[Combatant] = field(default_factory=list)  # current wave
    waves: list[list[dict]] = field(default_factory=list)  # all waves, resolved enemy templates
    wave_index: int = 0
    pending_wave: bool = False
    rng_counter: int = 0
    round: int = 0
    turn_order: list[str] = field(default_factory=list)
    status: str = STATUS_ACTIVE
    inventory: dict[str, int] = field(default_factory=dict)
    telegraphs: list[Telegraph] = field(default_factory=list)
    log: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "CombatState":
        d = dict(data)
        d["player"] = Combatant.from_dict(d["player"])
        d["enemies"] = [Combatant.from_dict(e) for e in d.get("enemies", [])]
        d["telegraphs"] = [Telegraph.from_dict(t) for t in d.get("telegraphs", [])]
        return cls(**d)

    def combatant(self, cid: str) -> Optional[Combatant]:
        if cid == self.player.id:
            return self.player
        for e in self.enemies:
            if e.id == cid:
                return e
        return None

    def living_enemies(self) -> list[Combatant]:
        return [e for e in self.enemies if e.alive]
