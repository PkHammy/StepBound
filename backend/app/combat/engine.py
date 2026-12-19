"""Deterministic, server-side turn-based combat engine (pure Python, standard library only).

Public API::

    state = start_encounter(encounter_def, player_stats, seed, inventory=None)
    legal_actions(state) -> list[dict]
    new_state, events = apply_action(state, action)   # never mutates ``state``

Actions: ``{"type": "attack", "target": <enemy id>}`` (target optional: first living enemy),
``{"type": "defend"}`` (halve damage until your next action) and
``{"type": "use_item", "item": "burst_heal" | "guard_tonic" | "smoke_bomb"}``.

Determinism: every call draws from a fresh ``random.Random`` seeded with
``sha256(f"{seed}:{rng_counter}")``; ``rng_counter`` is stored in the state and bumped per call.
The global ``random`` module is never used, so the same seed and the same actions always give the
same states and events.

Turn flow: each round, living combatants act in initiative order (higher first; ties: player,
then enemies in wave order). The state always rests at the player's decision point: an
``apply_action`` call runs the player's action, the enemies after the player in this round, the
end of round (DoTs, regen, effect timers), then the next round's enemies that act before the
player. So each enemy acts exactly once between two player decisions. When a wave dies the round
ends at once and the next wave spawns at the start of the next round.

Telegraphs: an enemy move with ``telegraph = n`` (1 or 2) appears in ``state.telegraphs`` when it
is within ``n`` of that enemy's actions (``turns_until`` = 1 means its next action), and a
``telegraph`` event is logged at each decision point while it is pending. Boss phase changes are
checked before telegraphs are computed. Data validation guarantees a telegraphed move is never
reached without its full warning.

Formulas are documented in ``app.combat.formulas``; affix hooks in ``app.combat.affixes``.
"""
from __future__ import annotations

import copy
import hashlib
import random
from typing import Any, Optional, Union

from . import affixes, formulas
from .affixes import AttackContext, effective_armor, effective_attack, heal
from .content import CONSUMABLES, ENCOUNTERS, ENEMIES
from .state import (
    SIDE_ENEMY,
    SIDE_PLAYER,
    STATUS_ACTIVE,
    STATUS_LOST,
    STATUS_WON,
    Combatant,
    CombatState,
    Move,
    Phase,
    Stats,
    StatusEffect,
    Telegraph,
)

PLAYER_ID = "player"
MAX_TELEGRAPH = 2
DOT_KINDS = ("poison", "bleed")


class IllegalActionError(ValueError):
    """Raised for actions that are not legal in the given state."""


# ---------------------------------------------------------------- setup


def _rng(state: CombatState) -> random.Random:
    digest = hashlib.sha256(f"{state.seed}:{state.rng_counter}".encode()).digest()
    state.rng_counter += 1
    return random.Random(int.from_bytes(digest[:8], "big"))


def validate_enemy_template(tpl: dict) -> None:
    """Reject enemy data that the engine cannot run fairly."""
    move_ids = {m["id"] for m in tpl.get("moves", [])}
    patterns = [tpl.get("pattern", [])] + [p["pattern"] for p in tpl.get("phases", [])]
    moves = {m["id"]: m for m in tpl.get("moves", [])}
    for pattern in patterns:
        if not pattern:
            raise ValueError(f"{tpl.get('id')}: empty move pattern")
        for idx, mid in enumerate(pattern):
            if mid not in move_ids:
                raise ValueError(f"{tpl.get('id')}: unknown move {mid!r} in pattern")
            tg = moves[mid].get("telegraph", 0)
            if not 0 <= tg <= MAX_TELEGRAPH:
                raise ValueError(f"{tpl.get('id')}: telegraph must be 0..{MAX_TELEGRAPH}")
            # A telegraphed move needs ``tg`` earlier slots in its pattern so the warning is shown
            # in full both at the start of the fight/phase and when the pattern wraps around.
            if tg and (idx < tg or len(pattern) <= tg):
                raise ValueError(f"{tpl.get('id')}: telegraphed move {mid!r} at index {idx} "
                                 f"needs at least {tg} moves before it")
    thresholds = [p["hp_below"] for p in tpl.get("phases", [])]
    if thresholds != sorted(thresholds, reverse=True):
        raise ValueError(f"{tpl.get('id')}: phases must be ordered by descending hp_below")


def _resolve_template(entry: Union[str, dict]) -> dict:
    if isinstance(entry, str):
        if entry not in ENEMIES:
            raise ValueError(f"unknown enemy {entry!r}")
        tpl = ENEMIES[entry]
    else:
        tpl = entry
    validate_enemy_template(tpl)
    Stats.from_dict(tpl["stats"])  # validate stats early
    return copy.deepcopy(tpl)


def _make_enemy(tpl: dict, cid: str) -> Combatant:
    stats = Stats.from_dict(tpl["stats"])
    return Combatant(
        id=cid,
        name=tpl["name"],
        side=SIDE_ENEMY,
        stats=stats,
        hp=stats.max_hp,
        template_id=tpl["id"],
        is_boss=bool(tpl.get("is_boss", False)),
        moves={m["id"]: Move.from_dict(m) for m in tpl["moves"]},
        pattern=list(tpl["pattern"]),
        phases=[Phase.from_dict(p) for p in tpl.get("phases", [])],
    )


def _make_player(player_stats: dict) -> Combatant:
    data = dict(player_stats)
    hp = data.pop("hp", None)
    data.pop("name", None)
    stats = Stats.from_dict(data)
    hp = stats.max_hp if hp is None else int(hp)
    if not 0 < hp <= stats.max_hp:
        raise ValueError("player hp must be in 1..max_hp")
    return Combatant(id=PLAYER_ID, name=player_stats.get("name", "You"), side=SIDE_PLAYER,
                     stats=stats, hp=hp)


def start_encounter(encounter_def: Union[str, dict], player_stats: dict, seed: Union[int, str],
                    inventory: Optional[dict[str, int]] = None) -> CombatState:
    """Create a new combat. ``encounter_def`` is an encounter dict or an id in ``ENCOUNTERS``.

    The state returned is already at the player's first decision point (enemies with higher
    initiative than the player may have acted; see ``state.log``).
    """
    if isinstance(encounter_def, str):
        if encounter_def not in ENCOUNTERS:
            raise ValueError(f"unknown encounter {encounter_def!r}")
        encounter_def = ENCOUNTERS[encounter_def]
    waves = [[_resolve_template(e) for e in wave] for wave in encounter_def["waves"]]
    if not waves or any(not w for w in waves):
        raise ValueError("encounter needs at least one non-empty wave")
    if not isinstance(seed, (int, str)) or isinstance(seed, bool):
        raise ValueError("seed must be an int or str")

    inv = {}
    for item, count in (inventory or {}).items():
        if item not in CONSUMABLES:
            raise ValueError(f"unknown consumable {item!r}")
        if int(count) < 0:
            raise ValueError("consumable counts must be >= 0")
        inv[item] = int(count)

    state = CombatState(
        encounter_id=encounter_def.get("id", "custom"),
        kind=encounter_def.get("kind", "skirmish"),
        seed=seed,
        player=_make_player(player_stats),
        waves=waves,
        inventory=inv,
        pending_wave=True,
    )
    rng = _rng(state)
    events: list[dict] = [{"type": "encounter_start", "encounter": state.encounter_id,
                           "kind": state.kind, "waves": len(waves)}]
    _begin_round(state, rng, events)
    _pause(state, events)
    state.log.extend(events)
    return state


# ---------------------------------------------------------------- actions


def legal_actions(state: CombatState) -> list[dict]:
    if state.status != STATUS_ACTIVE:
        return []
    actions: list[dict] = [{"type": "attack", "target": e.id} for e in state.living_enemies()]
    actions.append({"type": "defend"})
    for item in CONSUMABLES:
        if state.inventory.get(item, 0) > 0:
            actions.append({"type": "use_item", "item": item})
    return actions


def _normalize(state: CombatState, action: Any) -> dict:
    if not isinstance(action, dict) or "type" not in action:
        raise IllegalActionError("action must be a dict with a 'type'")
    action = dict(action)
    if action["type"] == "attack" and action.get("target") is None:
        living = state.living_enemies()
        if living:
            action["target"] = living[0].id
    if action not in legal_actions(state):
        raise IllegalActionError(f"illegal action: {action!r}")
    return action


def apply_action(state: CombatState, action: dict) -> tuple[CombatState, list[dict]]:
    """Apply the player's action and run the fight to the next decision point.

    Returns ``(new_state, events)``. The input state is not modified. Raises
    ``IllegalActionError`` if the fight is over or the action is not in ``legal_actions``.
    """
    if state.status != STATUS_ACTIVE:
        raise IllegalActionError(f"combat is over ({state.status})")
    action = _normalize(state, action)
    s = copy.deepcopy(state)
    rng = _rng(s)
    events: list[dict] = []

    _player_act(s, rng, action, events)
    wave_cleared = _resolve_deaths(s, events)

    if s.status == STATUS_ACTIVE and not wave_cleared:
        idx = s.turn_order.index(PLAYER_ID)
        for cid in s.turn_order[idx + 1:]:
            if _enemy_turn(s, rng, cid, events):
                break
    if s.status == STATUS_ACTIVE:
        _end_round(s, events)
    if s.status == STATUS_ACTIVE:
        _begin_round(s, rng, events)
    if s.status == STATUS_ACTIVE:
        _pause(s, events)
    else:
        s.telegraphs = []
    s.log.extend(events)
    return s, events


def _player_act(s: CombatState, rng: random.Random, action: dict, events: list) -> None:
    p = s.player
    p.remove_effects("defend")
    kind = action["type"]
    if kind == "attack":
        target = s.combatant(action["target"])
        _strike(s, rng, p, target, 1.0, events)
    elif kind == "defend":
        p.effects.append(StatusEffect("defend", -1, formulas.DEFEND_MULTIPLIER, PLAYER_ID))
        events.append({"type": "defend", "actor": PLAYER_ID})
    elif kind == "use_item":
        item = action["item"]
        s.inventory[item] -= 1
        ev = {"type": "item_used", "actor": PLAYER_ID, "item": item, "remaining": s.inventory[item]}
        if item == "burst_heal":
            ev["amount"] = heal(p, formulas.final_damage(formulas.BURST_HEAL_RATIO * p.stats.max_hp))
            ev["hp"] = p.hp
        elif item == "guard_tonic":
            cfg = CONSUMABLES["guard_tonic"]
            p.remove_effects("guard")
            p.effects.append(StatusEffect("guard", cfg["turns"], cfg["magnitude"], item))
            ev["turns"] = cfg["turns"]
        elif item == "smoke_bomb":
            p.remove_effects("smoke")
            p.effects.append(StatusEffect("smoke", -1, 1, item))
        events.append(ev)


# ---------------------------------------------------------------- attacks


def _strike(s: CombatState, rng: random.Random, attacker: Combatant, defender: Combatant,
            power: float, events: list, is_counter: bool = False) -> AttackContext:
    """Resolve one hit. See ``app.combat.formulas`` for the pipeline."""
    ctx = AttackContext(state=s, rng=rng, attacker=attacker, defender=defender, power=power,
                        events=events, strike=_strike, is_counter=is_counter)
    base = {"actor": attacker.id, "target": defender.id}

    if rng.random() < min(formulas.clamp01(defender.stats.dodge), formulas.DODGE_CAP):
        events.append({"type": "miss", **base, "reason": "dodge"})
        return ctx

    raw = effective_attack(attacker) * power
    if rng.random() < formulas.clamp01(attacker.stats.crit_chance):
        ctx.crit = True
        raw *= attacker.stats.crit_damage
    ctx.armor = effective_armor(defender)
    affixes.run("armor", ctx)
    ctx.damage = formulas.mitigate(raw, ctx.armor)
    if defender.has_effect("defend"):
        ctx.damage *= formulas.DEFEND_MULTIPLIER
    guard = min(defender.effect_total("guard"), 0.9)
    if guard > 0:
        ctx.damage *= 1 - guard
    affixes.run("incoming", ctx)
    ctx.final = formulas.final_damage(ctx.damage)
    defender.hp -= ctx.final
    events.append({"type": "hit", **base, "damage": ctx.final, "crit": ctx.crit,
                   "blocked": ctx.blocked, "counter": is_counter,
                   "target_hp": max(0, defender.hp)})
    affixes.run("after_hit", ctx)
    return ctx


def _apply_effect(target: Combatant, eff: dict, source: str, events: list) -> None:
    se = StatusEffect(kind=eff["kind"], turns=eff.get("turns", -1),
                      magnitude=eff.get("magnitude", 0), source=source)
    target.effects.append(se)
    events.append({"type": "effect_applied", "target": target.id, "effect": se.kind,
                   "turns": se.turns, "magnitude": se.magnitude})


def _enemy_turn(s: CombatState, rng: random.Random, cid: str, events: list) -> bool:
    """Run one enemy's turn. Returns True if the round must stop (fight over or wave cleared)."""
    enemy = s.combatant(cid)
    if enemy is None or not enemy.alive or not s.player.alive:
        return False
    _check_phases(enemy, events)
    move = enemy.moves[enemy.pattern[enemy.pattern_index % len(enemy.pattern)]]
    enemy.pattern_index = (enemy.pattern_index + 1) % len(enemy.pattern)
    events.append({"type": "enemy_move", "actor": enemy.id, "move": move.id, "name": move.name,
                   "telegraphed": move.telegraph > 0})
    if move.self_effect:
        _apply_effect(enemy, move.self_effect, enemy.id, events)
    if move.power > 0 and s.player.has_effect("smoke"):
        # Smoke Bomb: the whole move (every hit, and its on-hit effect) misses.
        s.player.remove_effects("smoke")
        events.append({"type": "miss", "actor": enemy.id, "target": PLAYER_ID, "reason": "smoke"})
    elif move.power > 0:
        for _ in range(move.hits):
            if not (enemy.alive and s.player.alive):
                break
            ctx = _strike(s, rng, enemy, s.player, move.power, events)
            if ctx.final > 0 and move.target_effect and s.player.alive:
                _apply_effect(s.player, move.target_effect, enemy.id, events)
    return _resolve_deaths(s, events) or s.status != STATUS_ACTIVE


# ---------------------------------------------------------------- round flow


def _check_phases(enemy: Combatant, events: list) -> None:
    while enemy.phase_index < len(enemy.phases):
        phase = enemy.phases[enemy.phase_index]
        if enemy.hp > phase.hp_below * enemy.stats.max_hp:
            break
        enemy.phase_index += 1
        enemy.pattern = list(phase.pattern)
        enemy.pattern_index = 0
        events.append({"type": "phase_change", "actor": enemy.id, "phase": enemy.phase_index,
                       "name": phase.name})
        if phase.on_enter:
            _apply_effect(enemy, phase.on_enter, enemy.id, events)


def _resolve_deaths(s: CombatState, events: list) -> bool:
    """Mark deaths and settle the outcome. Returns True if the current wave was just cleared."""
    for e in s.enemies:
        if not e.dead and e.hp <= 0:
            e.hp = 0
            e.dead = True
            events.append({"type": "death", "target": e.id, "name": e.name})
    if s.player.hp <= 0:
        s.player.hp = 0
        s.player.dead = True
        s.status = STATUS_LOST
        events.append({"type": "death", "target": PLAYER_ID, "name": s.player.name})
        events.append({"type": "defeat"})
        return False
    if s.enemies and not s.living_enemies() and not s.pending_wave:
        events.append({"type": "wave_cleared", "wave": s.wave_index + 1})
        if s.wave_index + 1 < len(s.waves):
            s.pending_wave = True
        else:
            s.status = STATUS_WON
            events.append({"type": "victory"})
        return True
    return False


def _spawn_next_wave(s: CombatState, events: list) -> None:
    idx = 0 if not s.enemies else s.wave_index + 1
    s.wave_index = idx
    s.enemies = [_make_enemy(tpl, f"w{idx + 1}e{i + 1}") for i, tpl in enumerate(s.waves[idx])]
    s.pending_wave = False
    events.append({"type": "wave_start", "wave": idx + 1, "of": len(s.waves),
                   "enemies": [{"id": e.id, "name": e.name, "template": e.template_id,
                                "hp": e.hp, "boss": e.is_boss} for e in s.enemies]})


def _begin_round(s: CombatState, rng: random.Random, events: list) -> None:
    if s.pending_wave:
        _spawn_next_wave(s, events)
    s.round += 1
    combatants = [s.player] + s.living_enemies()
    order = sorted(range(len(combatants)), key=lambda i: (-combatants[i].stats.initiative, i))
    s.turn_order = [combatants[i].id for i in order]
    events.append({"type": "round_start", "round": s.round, "order": list(s.turn_order)})
    for cid in s.turn_order:
        if cid == PLAYER_ID:
            break
        if _enemy_turn(s, rng, cid, events):
            break
    if s.status == STATUS_ACTIVE and s.pending_wave:
        # Wave died to thorns before the player acted: roll straight into the next round.
        _end_round(s, events)
        if s.status == STATUS_ACTIVE:
            _begin_round(s, rng, events)


def _end_round(s: CombatState, events: list) -> None:
    for c in [s.player] + s.living_enemies():
        for eff in list(c.effects):
            if eff.kind in DOT_KINDS and c.alive:
                dmg = max(1, int(eff.magnitude))
                c.hp -= dmg
                events.append({"type": "dot", "target": c.id, "effect": eff.kind, "damage": dmg,
                               "target_hp": max(0, c.hp)})
        affixes.run("round_end", s, c, events)
        kept = []
        for eff in c.effects:
            if eff.turns > 0:
                eff.turns -= 1
                if eff.turns == 0:
                    events.append({"type": "effect_expired", "target": c.id, "effect": eff.kind})
                    continue
            kept.append(eff)
        c.effects = kept
    _resolve_deaths(s, events)


def _pause(s: CombatState, events: list) -> None:
    """Settle phases and recompute telegraphs at the player's decision point."""
    telegraphs: list[Telegraph] = []
    for e in s.living_enemies():
        _check_phases(e, events)
        n = len(e.pattern)
        for i in range(min(MAX_TELEGRAPH, n)):
            move = e.moves[e.pattern[(e.pattern_index + i) % n]]
            if move.telegraph > i:
                telegraphs.append(Telegraph(e.id, e.name, move.id, move.name, i + 1))
    s.telegraphs = telegraphs
    for t in telegraphs:
        events.append({"type": "telegraph", "actor": t.source_id, "move": t.move_id,
                       "name": t.move_name, "turns_until": t.turns_until})
