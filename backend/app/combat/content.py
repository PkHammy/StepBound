"""Example content as plain data: mobs, one boss, consumables and two encounters.

Enemy templates: ``id``, ``name``, ``stats`` (``Stats`` fields), ``moves`` (list of ``Move``
dicts), ``pattern`` (move ids, cycled in order), optional ``is_boss`` and ``phases``.
"""
from __future__ import annotations

CONSUMABLES = {
    "burst_heal": {"name": "Burst Heal", "description": "Restore 35% of max HP."},
    "guard_tonic": {"name": "Guard Tonic", "description": "Take 50% less damage for 3 rounds.",
                    "magnitude": 0.5, "turns": 3},
    "smoke_bomb": {"name": "Smoke Bomb", "description": "The next enemy attack misses."},
}

MOBS: dict[str, dict] = {
    "bog_slime": {
        "id": "bog_slime",
        "name": "Bog Slime",
        "stats": {"max_hp": 40, "attack": 6, "armor": 10, "crit_chance": 0.0, "dodge": 0.0,
                  "initiative": 5, "hp_regen": 2},
        "moves": [
            {"id": "slam", "name": "Slam", "power": 1.0},
            {"id": "acid_splash", "name": "Acid Splash", "power": 0.5,
             "target_effect": {"kind": "poison", "turns": 2, "magnitude": 2}},
        ],
        "pattern": ["slam", "acid_splash"],
    },
    "goblin_skirmisher": {
        "id": "goblin_skirmisher",
        "name": "Goblin Skirmisher",
        "stats": {"max_hp": 30, "attack": 9, "armor": 5, "crit_chance": 0.15, "crit_damage": 1.75,
                  "dodge": 0.15, "initiative": 14, "bleed": 0.2},
        "moves": [
            {"id": "stab", "name": "Stab", "power": 1.0},
            {"id": "flurry", "name": "Flurry", "power": 0.6, "hits": 2},
        ],
        "pattern": ["stab", "stab", "flurry"],
    },
    "bone_archer": {
        "id": "bone_archer",
        "name": "Bone Archer",
        "stats": {"max_hp": 28, "attack": 11, "armor": 0, "crit_chance": 0.1, "dodge": 0.05,
                  "initiative": 12, "armor_pierce": 15},
        "moves": [
            {"id": "shot", "name": "Shot", "power": 1.0},
            {"id": "aimed_shot", "name": "Aimed Shot", "power": 1.6},
        ],
        "pattern": ["shot", "shot", "aimed_shot"],
    },
}

BOSSES: dict[str, dict] = {
    "pavement_colossus": {
        "id": "pavement_colossus",
        "name": "The Pavement Colossus",
        "is_boss": True,
        "stats": {"max_hp": 400, "attack": 14, "armor": 30, "crit_chance": 0.05,
                  "dodge": 0.0, "initiative": 8, "block_chance": 0.1, "thorns": 0.05},
        "moves": [
            {"id": "pound", "name": "Pound", "power": 1.0},
            {"id": "tar_spit", "name": "Tar Spit", "power": 0.6,
             "target_effect": {"kind": "poison", "turns": 3, "magnitude": 4}},
            {"id": "quake_slam", "name": "Quake Slam", "power": 2.6, "telegraph": 2},
            {"id": "harden", "name": "Harden", "power": 0,
             "self_effect": {"kind": "armor_up", "turns": 2, "magnitude": 40}},
            {"id": "rubble_barrage", "name": "Rubble Barrage", "power": 0.55, "hits": 3},
            {"id": "cataclysm", "name": "Cataclysm", "power": 3.2, "telegraph": 1},
        ],
        "pattern": ["pound", "tar_spit", "pound", "quake_slam", "harden"],
        "phases": [
            {"name": "Crumbling Fury", "hp_below": 0.5,
             "on_enter": {"kind": "attack_up", "turns": -1, "magnitude": 0.25},
             "pattern": ["rubble_barrage", "pound", "quake_slam", "tar_spit", "cataclysm", "harden"]},
        ],
    },
}

ENEMIES: dict[str, dict] = {**MOBS, **BOSSES}

ENCOUNTERS: dict[str, dict] = {
    "meadow_skirmish": {
        "id": "meadow_skirmish",
        "kind": "skirmish",
        "waves": [
            ["bog_slime", "bog_slime"],
            ["goblin_skirmisher", "bone_archer"],
            ["goblin_skirmisher", "goblin_skirmisher", "bone_archer"],
        ],
    },
    "colossus_boss": {
        "id": "colossus_boss",
        "kind": "boss",
        "waves": [["pavement_colossus"]],
    },
}
