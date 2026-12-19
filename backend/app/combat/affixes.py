"""Affix hooks.

The engine calls the functions registered at each hook point, in registration order, so new affix
effects plug in without touching the engine. Hook points:

* ``armor(ctx)``: adjust ``ctx.armor`` before mitigation.
* ``incoming(ctx)``: adjust ``ctx.damage`` (pre-rounding float) after mitigation.
* ``after_hit(ctx)``: react to a landed hit (``ctx.final`` is the damage dealt).
* ``round_end(state, combatant, events)``: per living combatant at the end of a round.

Hooks must draw randomness only from ``ctx.rng`` and always in the same order so fights stay
deterministic. Formulas are documented in ``app.combat.formulas``.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Callable, Optional

from . import formulas
from .state import CombatState, Combatant, StatusEffect


@dataclass
class AttackContext:
    state: CombatState
    rng: random.Random
    attacker: Combatant
    defender: Combatant
    power: float
    events: list
    strike: Callable[..., "AttackContext"]  # engine's attack resolver, for counterattacks
    is_counter: bool = False
    armor: float = 0
    damage: float = 0
    crit: bool = False
    blocked: bool = False
    final: int = 0
    tags: list = field(default_factory=list)


HOOKS: dict[str, list[Callable]] = {"armor": [], "incoming": [], "after_hit": [], "round_end": []}


def register(point: str) -> Callable:
    if point not in HOOKS:
        raise ValueError(f"unknown hook point {point!r}")

    def deco(fn: Callable) -> Callable:
        HOOKS[point].append(fn)
        return fn

    return deco


def run(point: str, *args) -> None:
    for fn in HOOKS[point]:
        fn(*args)


def effective_attack(c: Combatant) -> float:
    return c.stats.attack * (1 + c.effect_total("attack_up"))


def effective_armor(c: Combatant) -> float:
    return c.stats.armor + c.effect_total("armor_up")


def heal(c: Combatant, amount: int) -> int:
    amount = max(0, min(int(amount), c.stats.max_hp - c.hp))
    c.hp += amount
    return amount


# ---------------------------------------------------------------- built-in affixes


@register("armor")
def _armor_pierce(ctx: AttackContext) -> None:
    ctx.armor = max(0.0, ctx.armor - ctx.attacker.stats.armor_pierce)


@register("incoming")
def _block(ctx: AttackContext) -> None:
    chance = min(ctx.defender.stats.block_chance, formulas.BLOCK_CAP)
    if chance > 0 and ctx.rng.random() < chance:
        ctx.blocked = True
        ctx.damage *= formulas.BLOCK_MULTIPLIER


@register("after_hit")
def _lifesteal(ctx: AttackContext) -> None:
    ls = ctx.attacker.stats.lifesteal
    if ls > 0 and ctx.attacker.alive:
        amt = heal(ctx.attacker, math.floor(ctx.final * ls))
        if amt:
            ctx.events.append({"type": "lifesteal", "actor": ctx.attacker.id, "amount": amt})


@register("after_hit")
def _bleed(ctx: AttackContext) -> None:
    chance = ctx.attacker.stats.bleed
    if chance > 0 and ctx.defender.alive and ctx.rng.random() < chance:
        mag = max(1, formulas.round_half_up(effective_attack(ctx.attacker) * formulas.BLEED_RATIO))
        eff = StatusEffect("bleed", formulas.BLEED_TURNS, mag, ctx.attacker.id)
        ctx.defender.effects.append(eff)
        ctx.events.append({"type": "effect_applied", "target": ctx.defender.id, "effect": "bleed",
                           "turns": eff.turns, "magnitude": mag})


@register("after_hit")
def _thorns(ctx: AttackContext) -> None:
    th = ctx.defender.stats.thorns
    if th > 0 and ctx.attacker.alive:
        dmg = max(1, math.floor(ctx.final * th))
        ctx.attacker.hp -= dmg
        ctx.events.append({"type": "thorns", "actor": ctx.defender.id, "target": ctx.attacker.id,
                           "damage": dmg, "target_hp": max(0, ctx.attacker.hp)})


@register("after_hit")
def _counterattack(ctx: AttackContext) -> None:
    chance = ctx.defender.stats.counterattack
    if ctx.is_counter or chance <= 0 or not ctx.defender.alive or not ctx.attacker.alive:
        return
    if ctx.rng.random() < chance:
        ctx.events.append({"type": "counterattack", "actor": ctx.defender.id, "target": ctx.attacker.id})
        ctx.strike(ctx.state, ctx.rng, ctx.defender, ctx.attacker, formulas.COUNTER_POWER,
                   ctx.events, is_counter=True)


@register("round_end")
def _hp_regen(state: CombatState, c: Combatant, events: list) -> None:
    if c.stats.hp_regen > 0 and c.alive:
        amt = heal(c, c.stats.hp_regen)
        if amt:
            events.append({"type": "regen", "target": c.id, "amount": amt, "hp": c.hp})


def find_effect(c: Combatant, kind: str) -> Optional[StatusEffect]:
    for e in c.effects:
        if e.kind == kind:
            return e
    return None
