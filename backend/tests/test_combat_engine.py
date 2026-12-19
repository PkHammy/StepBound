"""Tests for the pure combat engine (app.combat). No DB or web code involved."""
import copy
import json

import pytest

from app.combat import (
    BOSSES,
    CONSUMABLES,
    ENCOUNTERS,
    MOBS,
    CombatState,
    IllegalActionError,
    apply_action,
    legal_actions,
    start_encounter,
    validate_enemy_template,
)
from app.combat import affixes, formulas

STRONG = {"max_hp": 400, "attack": 40, "armor": 30, "crit_chance": 0.1, "dodge": 0.05,
          "initiative": 10}
PLAIN = {"max_hp": 100, "attack": 10, "armor": 0, "crit_chance": 0.0, "dodge": 0.0,
         "initiative": 10}


def dummy(**overrides):
    """A predictable enemy: 20 attack, no crits/dodge, always 'hit' at power 1."""
    tpl = {
        "id": "dummy", "name": "Training Dummy",
        "stats": {"max_hp": 1000, "attack": 20, "armor": 0, "crit_chance": 0.0, "dodge": 0.0,
                  "initiative": 1},
        "moves": [{"id": "hit", "name": "Hit", "power": 1.0}],
        "pattern": ["hit"],
    }
    for k, v in overrides.items():
        if k == "stats":
            tpl["stats"].update(v)
        else:
            tpl[k] = v
    return tpl


def enc(*waves, kind="skirmish"):
    return {"id": "test", "kind": kind, "waves": [list(w) for w in waves]}


def hits_on(events, target, actor=None):
    return [e for e in events if e["type"] == "hit" and e["target"] == target
            and (actor is None or e["actor"] == actor)]


def run(state, policy, limit=500):
    """Play until the fight ends. Returns (final_state, list of (state_before, action, events))."""
    steps = []
    for _ in range(limit):
        if state.status != "active":
            break
        action = policy(state)
        new, events = apply_action(state, action)
        steps.append((state, action, events))
        state = new
    return state, steps


def always_attack(state):
    return {"type": "attack"}


# ---------------------------------------------------------------- formulas


def test_mitigation_has_diminishing_returns_and_minimum_one():
    assert formulas.mitigate(100, 0) == 100
    assert formulas.mitigate(100, 100) == 50
    assert formulas.mitigate(100, 300) == 25
    assert formulas.mitigate(100, -50) == 100  # negative armor treated as 0
    assert formulas.final_damage(0.01) == 1
    assert formulas.final_damage(2.5) == 3


def test_player_hit_uses_armor_formula():
    s = start_encounter(enc([dummy(stats={"armor": 100})]), PLAIN, seed=1)
    s2, ev = apply_action(s, {"type": "attack", "target": "w1e1"})
    assert hits_on(ev, "w1e1", "player")[0]["damage"] == 5  # 10 * 100/200
    s = start_encounter(enc([dummy(stats={"armor": 100000})]), PLAIN, seed=1)
    _, ev = apply_action(s, {"type": "attack"})
    assert hits_on(ev, "w1e1", "player")[0]["damage"] == 1


# ---------------------------------------------------------------- determinism and serialization


def test_same_seed_same_actions_identical_result():
    a, sa = run(start_encounter("colossus_boss", STRONG, seed=42, inventory={"burst_heal": 2}),
                always_attack)
    b, sb = run(start_encounter("colossus_boss", STRONG, seed=42, inventory={"burst_heal": 2}),
                always_attack)
    assert a.to_dict() == b.to_dict()
    assert [ev for _, _, ev in sa] == [ev for _, _, ev in sb]


def test_different_seed_changes_outcome():
    a, _ = run(start_encounter("meadow_skirmish", STRONG, seed=1), always_attack)
    b, _ = run(start_encounter("meadow_skirmish", STRONG, seed=2), always_attack)
    assert a.log != b.log


def test_string_seed_supported_and_deterministic():
    a = start_encounter("meadow_skirmish", STRONG, seed="session-abc")
    b = start_encounter("meadow_skirmish", STRONG, seed="session-abc")
    assert apply_action(a, {"type": "attack"})[1] == apply_action(b, {"type": "attack"})[1]


def test_serialization_round_trip_through_json_every_step():
    s = start_encounter("colossus_boss", STRONG, seed=7, inventory={"smoke_bomb": 1, "guard_tonic": 1})
    actions = [{"type": "use_item", "item": "smoke_bomb"}, {"type": "use_item", "item": "guard_tonic"},
               {"type": "defend"}] + [{"type": "attack"}] * 200
    for action in actions:
        if s.status != "active":
            break
        blob = json.dumps(s.to_dict())
        restored = CombatState.from_dict(json.loads(blob))
        assert restored == s
        assert restored.to_dict() == s.to_dict()
        # Continuing from the restored copy gives exactly the same result.
        s1, e1 = apply_action(s, action)
        s2, e2 = apply_action(restored, action)
        assert e1 == e2 and s1.to_dict() == s2.to_dict()
        s = s1
    assert s.status in ("won", "lost")


def test_apply_action_does_not_mutate_input():
    s = start_encounter("meadow_skirmish", STRONG, seed=3, inventory={"burst_heal": 1})
    for action in [{"type": "attack"}, {"type": "use_item", "item": "burst_heal"}, {"type": "defend"}]:
        before = copy.deepcopy(s.to_dict())
        new, _ = apply_action(s, action)
        assert s.to_dict() == before
        assert new is not s and new.player is not s.player
        s = new


def test_start_encounter_does_not_mutate_content_or_inputs():
    content_before = copy.deepcopy(ENCOUNTERS), copy.deepcopy(MOBS), copy.deepcopy(BOSSES)
    stats = dict(STRONG)
    inv = {"burst_heal": 1}
    s, _ = run(start_encounter("colossus_boss", stats, seed=5, inventory=inv), always_attack)
    assert (ENCOUNTERS, MOBS, BOSSES) == content_before
    assert stats == STRONG and inv == {"burst_heal": 1}


# ---------------------------------------------------------------- legal / illegal actions


def test_legal_actions_lists_targets_defend_and_owned_items():
    s = start_encounter("meadow_skirmish", STRONG, seed=1, inventory={"burst_heal": 1, "smoke_bomb": 0})
    acts = legal_actions(s)
    assert {"type": "attack", "target": "w1e1"} in acts
    assert {"type": "attack", "target": "w1e2"} in acts
    assert {"type": "defend"} in acts
    assert {"type": "use_item", "item": "burst_heal"} in acts
    assert {"type": "use_item", "item": "smoke_bomb"} not in acts


@pytest.mark.parametrize("action", [
    {"type": "fireball"},
    {"type": "attack", "target": "nobody"},
    {"type": "attack", "target": "player"},
    {"type": "use_item", "item": "smoke_bomb"},  # not owned
    {"type": "use_item", "item": "mega_potion"},
    {"type": "use_item"},
    {"type": "defend", "extra": 1},
    "attack",
    None,
])
def test_illegal_actions_rejected(action):
    s = start_encounter("meadow_skirmish", STRONG, seed=1, inventory={"burst_heal": 1})
    with pytest.raises(IllegalActionError):
        apply_action(s, action)


def test_cannot_attack_dead_enemy_or_act_after_fight_ends():
    s = start_encounter(enc([dummy(stats={"max_hp": 5}), dummy()]), PLAIN, seed=1)
    s, ev = apply_action(s, {"type": "attack", "target": "w1e1"})
    assert any(e["type"] == "death" and e["target"] == "w1e1" for e in ev)
    with pytest.raises(IllegalActionError):
        apply_action(s, {"type": "attack", "target": "w1e1"})
    # Default target skips the dead enemy.
    _, ev = apply_action(s, {"type": "attack"})
    assert hits_on(ev, "w1e2", "player")

    won, _ = run(start_encounter(enc([dummy(stats={"max_hp": 5})]), PLAIN, seed=1), always_attack)
    assert won.status == "won" and legal_actions(won) == []
    with pytest.raises(IllegalActionError):
        apply_action(won, {"type": "defend"})


def test_invalid_setup_rejected():
    with pytest.raises(ValueError):
        start_encounter("no_such_encounter", PLAIN, seed=1)
    with pytest.raises(ValueError):
        start_encounter(enc(["no_such_mob"]), PLAIN, seed=1)
    with pytest.raises(ValueError):
        start_encounter("meadow_skirmish", {**PLAIN, "mana": 5}, seed=1)
    with pytest.raises(ValueError):
        start_encounter("meadow_skirmish", PLAIN, seed=1, inventory={"elixir": 1})
    with pytest.raises(ValueError):
        start_encounter("meadow_skirmish", PLAIN, seed=1.5)


# ---------------------------------------------------------------- win / loss


def test_skirmish_win_path_clears_three_waves():
    final, steps = run(start_encounter("meadow_skirmish", STRONG, seed=11), always_attack)
    assert final.status == "won"
    assert len(ENCOUNTERS["meadow_skirmish"]["waves"]) == 3
    waves = [e["wave"] for e in final.log if e["type"] == "wave_start"]
    assert waves == [1, 2, 3]
    assert final.log[-1]["type"] == "victory"
    assert final.player.hp > 0 and final.telegraphs == []


def test_loss_path():
    weak = {"max_hp": 20, "attack": 1, "armor": 0, "crit_chance": 0, "dodge": 0, "initiative": 1}
    final, _ = run(start_encounter("meadow_skirmish", weak, seed=11), always_attack)
    assert final.status == "lost"
    assert final.player.hp == 0
    assert final.log[-1]["type"] == "defeat"
    assert legal_actions(final) == []


def test_boss_can_be_won():
    final, _ = run(start_encounter("colossus_boss", {**STRONG, "max_hp": 2000}, seed=9), always_attack)
    assert final.status == "won"
    assert any(e["type"] == "phase_change" for e in final.log)


# ---------------------------------------------------------------- boss telegraphs and phases


@pytest.mark.parametrize("seed", [1, 2, 3, 99, "boss-seed"])
def test_telegraph_always_precedes_big_attack(seed):
    s = start_encounter("colossus_boss", {**STRONG, "max_hp": 5000, "attack": 25}, seed=seed)
    final, steps = run(s, always_attack)
    states = [st for st, _, _ in steps]
    boss_moves = BOSSES["pavement_colossus"]["moves"]
    telegraph_len = {m["id"]: m.get("telegraph", 0) for m in boss_moves}
    fired = 0
    for i, (before, _, events) in enumerate(steps):
        for ev in events:
            if ev["type"] != "enemy_move" or telegraph_len[ev["move"]] == 0:
                continue
            fired += 1
            n = telegraph_len[ev["move"]]
            # The decision point right before shows it as the next action...
            assert any(t.move_id == ev["move"] and t.turns_until == 1 for t in before.telegraphs)
            # ...and with a 2-turn telegraph, the one before that shows it 2 turns out.
            if n == 2:
                assert i >= 1
                assert any(t.move_id == ev["move"] and t.turns_until == 2
                           for t in states[i - 1].telegraphs)
    assert fired >= 3
    moves_used = {e["move"] for e in final.log if e["type"] == "enemy_move"}
    assert {"quake_slam", "cataclysm"} <= moves_used  # both phases' big attacks seen


def test_telegraph_logged_as_event_and_exposed_in_state_json():
    s = start_encounter("colossus_boss", {**STRONG, "max_hp": 5000}, seed=1)
    seen = None
    for _ in range(10):
        s, ev = apply_action(s, {"type": "defend"})
        if s.telegraphs:
            seen = ev
            break
    assert seen is not None
    assert any(e["type"] == "telegraph" for e in seen)
    tg = s.to_dict()["telegraphs"][0]
    assert set(tg) == {"source_id", "source_name", "move_id", "move_name", "turns_until"}


def test_phase_change_switches_pattern_and_enrages():
    s = start_encounter("colossus_boss", {**STRONG, "max_hp": 5000, "attack": 400, "crit_chance": 0},
                        seed=4)
    s, ev = apply_action(s, {"type": "attack"})
    boss = s.enemies[0]
    assert boss.hp <= 200
    assert any(e["type"] == "phase_change" for e in ev)
    assert boss.phase_index == 1
    assert boss.pattern == BOSSES["pavement_colossus"]["phases"][0]["pattern"]
    assert boss.has_effect("attack_up")


def test_boss_data_validation_rejects_untelegraphable_patterns():
    bad = copy.deepcopy(BOSSES["pavement_colossus"])
    bad["pattern"] = ["quake_slam", "pound"]
    with pytest.raises(ValueError):
        validate_enemy_template(bad)
    bad = copy.deepcopy(BOSSES["pavement_colossus"])
    bad["moves"][0]["telegraph"] = 3
    with pytest.raises(ValueError):
        validate_enemy_template(bad)
    for tpl in list(MOBS.values()) + list(BOSSES.values()):
        validate_enemy_template(tpl)


# ---------------------------------------------------------------- consumables and defend


def test_burst_heal():
    s = start_encounter(enc([dummy()]), {**PLAIN, "hp": 30}, seed=1, inventory={"burst_heal": 1})
    s, ev = apply_action(s, {"type": "use_item", "item": "burst_heal"})
    used = [e for e in ev if e["type"] == "item_used"][0]
    assert used["amount"] == 35  # 35% of 100
    assert s.inventory["burst_heal"] == 0
    assert s.player.hp == 30 + 35 - 20  # then the dummy hits for 20
    assert {"type": "use_item", "item": "burst_heal"} not in legal_actions(s)


def test_burst_heal_caps_at_max_hp():
    s = start_encounter(enc([dummy()]), {**PLAIN, "hp": 90}, seed=1, inventory={"burst_heal": 1})
    _, ev = apply_action(s, {"type": "use_item", "item": "burst_heal"})
    assert [e for e in ev if e["type"] == "item_used"][0]["amount"] == 10


def test_guard_tonic_reduces_damage_for_three_rounds():
    s = start_encounter(enc([dummy()]), PLAIN, seed=1, inventory={"guard_tonic": 1})
    s, ev = apply_action(s, {"type": "use_item", "item": "guard_tonic"})
    taken = [hits_on(ev, "player")[0]["damage"]]
    for _ in range(3):
        s, ev = apply_action(s, {"type": "attack"})
        taken.append(hits_on(ev, "player")[0]["damage"])
    assert taken == [10, 10, 10, 20]
    assert any(e["type"] == "effect_expired" and e["effect"] == "guard" for e in s.log)


def test_smoke_bomb_skips_next_enemy_attack_only():
    s = start_encounter(enc([dummy()]), PLAIN, seed=1, inventory={"smoke_bomb": 1})
    s, ev = apply_action(s, {"type": "use_item", "item": "smoke_bomb"})
    assert any(e["type"] == "miss" and e["reason"] == "smoke" for e in ev)
    assert hits_on(ev, "player") == [] and s.player.hp == 100
    s, ev = apply_action(s, {"type": "attack"})
    assert hits_on(ev, "player")[0]["damage"] == 20


def test_smoke_bomb_covers_whole_multi_hit_move():
    tpl = dummy(moves=[{"id": "flurry", "name": "Flurry", "power": 0.5, "hits": 3,
                        "target_effect": {"kind": "poison", "turns": 2, "magnitude": 5}}],
                pattern=["flurry"])
    s = start_encounter(enc([tpl]), PLAIN, seed=1, inventory={"smoke_bomb": 1})
    s, ev = apply_action(s, {"type": "use_item", "item": "smoke_bomb"})
    assert hits_on(ev, "player") == [] and not s.player.has_effect("poison")
    s, ev = apply_action(s, {"type": "defend"})
    assert len(hits_on(ev, "player")) == 3


def test_defend_halves_damage_until_next_action():
    s = start_encounter(enc([dummy()]), PLAIN, seed=1)
    s, ev = apply_action(s, {"type": "defend"})
    assert hits_on(ev, "player")[0]["damage"] == 10
    s, ev = apply_action(s, {"type": "attack"})
    assert hits_on(ev, "player")[0]["damage"] == 20


def test_defend_also_covers_faster_enemies_next_round():
    fast = dummy(stats={"initiative": 50})
    s = start_encounter(enc([fast]), PLAIN, seed=1)
    assert hits_on(s.log, "player")[0]["damage"] == 20  # acted before the player in round 1
    s, ev = apply_action(s, {"type": "defend"})
    assert hits_on(ev, "player")[0]["damage"] == 10  # round 2, before the player's next action


# ---------------------------------------------------------------- turn order and effects


def test_initiative_orders_turns():
    s = start_encounter(enc([dummy(stats={"initiative": 50}), dummy(stats={"initiative": 1})]),
                        PLAIN, seed=1)
    assert s.turn_order == ["w1e1", "player", "w1e2"]
    assert [e["actor"] for e in s.log if e["type"] == "enemy_move"] == ["w1e1"]
    s, ev = apply_action(s, {"type": "attack", "target": "w1e2"})
    assert [e["actor"] for e in ev if e["type"] == "enemy_move"] == ["w1e2", "w1e1"]


def test_poison_ticks_and_expires():
    tpl = dummy(moves=[{"id": "spit", "name": "Spit", "power": 0.1,
                        "target_effect": {"kind": "poison", "turns": 2, "magnitude": 4}},
                       {"id": "wait", "name": "Wait", "power": 0}],
                pattern=["spit", "wait", "wait"])
    s = start_encounter(enc([tpl]), PLAIN, seed=1)
    dots = []
    for _ in range(3):
        s, ev = apply_action(s, {"type": "defend"})
        dots += [e["damage"] for e in ev if e["type"] == "dot"]
    assert dots == [4, 4]
    assert not s.player.has_effect("poison")


def test_effective_stat_buffs_from_moves():
    tpl = dummy(moves=[{"id": "harden", "name": "Harden", "power": 0,
                        "self_effect": {"kind": "armor_up", "turns": 3, "magnitude": 100}}],
                pattern=["harden"], stats={"initiative": 50})
    s = start_encounter(enc([tpl]), PLAIN, seed=1)
    _, ev = apply_action(s, {"type": "attack"})
    assert hits_on(ev, "w1e1", "player")[0]["damage"] == 5


# ---------------------------------------------------------------- affixes


def test_armor_pierce_lifesteal_and_bleed():
    p = {**PLAIN, "armor_pierce": 100, "lifesteal": 0.5, "bleed": 1.0, "hp": 50}
    s = start_encounter(enc([dummy(stats={"armor": 100, "attack": 0.0001})]), p, seed=1)
    s, ev = apply_action(s, {"type": "attack"})
    assert hits_on(ev, "w1e1", "player")[0]["damage"] == 10  # armor fully pierced
    assert [e for e in ev if e["type"] == "lifesteal"][0]["amount"] == 5
    assert any(e["type"] == "effect_applied" and e["effect"] == "bleed" for e in ev)
    assert any(e["type"] == "dot" and e["target"] == "w1e1" for e in ev)


def test_thorns_block_counterattack_and_regen():
    tpl = dummy(stats={"thorns": 0.5, "block_chance": 1.0, "counterattack": 1.0, "hp_regen": 3,
                       "attack": 10})
    s = start_encounter(enc([tpl]), {**PLAIN, "attack": 40}, seed=1)
    s, ev = apply_action(s, {"type": "attack"})
    hit = hits_on(ev, "w1e1", "player")[0]
    assert hit["blocked"] and hit["damage"] == 20
    assert [e for e in ev if e["type"] == "thorns"][0]["damage"] == 10
    counter = [e for e in ev if e["type"] == "hit" and e["counter"]]
    assert counter and counter[0]["damage"] == 5  # 10 attack * 0.5 power
    assert any(e["type"] == "regen" and e["target"] == "w1e1" for e in ev)


def test_custom_affix_hook_can_be_registered():
    def double_damage_vs_dummies(ctx):
        if ctx.defender.template_id == "dummy":
            ctx.damage *= 2

    affixes.HOOKS["incoming"].append(double_damage_vs_dummies)
    try:
        s = start_encounter(enc([dummy()]), PLAIN, seed=1)
        _, ev = apply_action(s, {"type": "attack"})
        assert hits_on(ev, "w1e1", "player")[0]["damage"] == 20
    finally:
        affixes.HOOKS["incoming"].remove(double_damage_vs_dummies)
    with pytest.raises(ValueError):
        affixes.register("nope")


def test_content_is_well_formed():
    assert set(CONSUMABLES) == {"burst_heal", "guard_tonic", "smoke_bomb"}
    assert len(MOBS) >= 2 and len(BOSSES) == 1
    boss = BOSSES["pavement_colossus"]
    assert any(m.get("telegraph") for m in boss["moves"]) and boss["phases"]
