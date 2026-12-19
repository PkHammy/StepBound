"""Combat formulas. All randomness comes from the ``random.Random`` passed in.

Damage pipeline for one hit (attacker A, defender D, move power P):

1. Smoke: if the player holds a Smoke Bomb charge, the next enemy attacking move (all its hits)
   misses and the charge is used (handled per move in the engine).
2. Dodge: miss if ``rng < min(D.dodge, DODGE_CAP)``.
3. Crit: ``raw = attack(A) * P``, times ``A.crit_damage`` if ``rng < A.crit_chance``.
   ``attack(A) = A.attack * (1 + sum of attack_up magnitudes)``.
4. Armor (diminishing returns):
   ``armor_eff = max(0, D.armor + sum of armor_up - A.armor_pierce)``
   ``mitigated = raw * 100 / (100 + armor_eff)``
   so 100 armor halves damage, 300 armor quarters it, and armor never reaches immunity.
5. Multipliers: Defend x0.5, Guard Tonic x(1 - magnitude), block (``rng < D.block_chance``,
   capped at BLOCK_CAP) x0.5.
6. ``final = max(1, round_half_up(mitigated))``: every landed hit deals at least 1.

After a landed hit: lifesteal heals A by ``floor(final * A.lifesteal)``; thorns deal
``max(1, floor(final * D.thorns))`` to A (no further reactions); bleed applies a 3-round DoT of
``max(1, round(attack(A) * 0.2))`` per round with chance ``A.bleed``; counterattack makes D strike
A at power 0.5 with chance ``D.counterattack`` (counters never chain).

End of each round: DoTs (poison, bleed) deal their magnitude ignoring armor, then hp_regen heals,
then timed effects tick down by one and expire at 0.

Burst Heal restores ``max(1, round_half_up(0.35 * max_hp))``.
"""
from __future__ import annotations

import math

DODGE_CAP = 0.6
BLOCK_CAP = 0.75
DEFEND_MULTIPLIER = 0.5
BLOCK_MULTIPLIER = 0.5
COUNTER_POWER = 0.5
BLEED_TURNS = 3
BLEED_RATIO = 0.2
BURST_HEAL_RATIO = 0.35


def round_half_up(x: float) -> int:
    return int(math.floor(x + 0.5))


def mitigate(raw: float, armor: float) -> float:
    armor = max(0.0, armor)
    return raw * 100.0 / (100.0 + armor)


def final_damage(amount: float) -> int:
    return max(1, round_half_up(amount))


def clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))
