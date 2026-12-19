"""Pure, deterministic turn-based combat engine (Phase 3 groundwork). No DB, no web code.

See ``app.combat.engine`` for the API and turn flow, ``app.combat.formulas`` for the math and
``app.combat.affixes`` for affix hooks.
"""
from .content import BOSSES, CONSUMABLES, ENCOUNTERS, ENEMIES, MOBS
from .engine import (
    IllegalActionError,
    apply_action,
    legal_actions,
    start_encounter,
    validate_enemy_template,
)
from .state import (
    STATUS_ACTIVE,
    STATUS_LOST,
    STATUS_WON,
    Combatant,
    CombatState,
    Stats,
    StatusEffect,
    Telegraph,
)

__all__ = [
    "BOSSES", "CONSUMABLES", "ENCOUNTERS", "ENEMIES", "MOBS",
    "IllegalActionError", "apply_action", "legal_actions", "start_encounter",
    "validate_enemy_template",
    "STATUS_ACTIVE", "STATUS_LOST", "STATUS_WON",
    "Combatant", "CombatState", "Stats", "StatusEffect", "Telegraph",
]
