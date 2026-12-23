"""Replay a saved original-game prefix against the simulator, without Java or a display."""

import argparse
import gzip
import json
import os
from pathlib import Path
import re
import sys

from .oracle_smoke import FIXED_FRAME_TIMING, event_deck_grid, projected_delta, simulator_header, terminal_outcome


EVENT_GRID_OPTIONS = {"Bonfire Elementals": ("continue", "offer", "leave"), "Transmorgrifier": ("pray", "leave"),
                      "Duplicator": ("pray", "leave"), "The Library": ("read", "sleep", "leave")}


COMBAT_LOCAL_RNG = ("aiRng", "monsterHpRng", "potionRng", "shuffleRng", "miscRng", "cardRandomRng", "cardRng")
SEEDED_RNG = COMBAT_LOCAL_RNG + ("eventRng", "mapRng", "merchantRng", "monsterRng", "NeowEvent.rng", "relicRng", "treasureRng")


def read_recording(trace, count):
    header = json.loads(next(iter(trace), "null"))
    if not isinstance(header, dict) or header.get("type") != "header":
        raise ValueError("missing original trace header")
    rows = [json.loads(line) for line in trace]
    if len(rows) != count:
        raise ValueError(f"expected {count} recorded decisions, found {len(rows)}")
    for step, row in enumerate(rows, 1):
        if (not isinstance(row, dict) or row.get("step") != step or
                not isinstance(row.get("command"), str) or not isinstance(row.get("original"), dict)):
            raise ValueError(f"invalid decision {step}")
        if row["command"].startswith("console ") and header.get("mode") != "diagnostic":
            raise ValueError("console setup requires a diagnostic recording")
    return header, rows


CLAW_CARD_SPEC = {
    "label": "Claw", "ids": ("Claw", "Gash"), "extension": 2,
    "fields": (("base_damage", "base_damage"), ("card_damage", "damage")),
}
GENETIC_BLOCK_SPEC = {
    "label": "Genetic Algorithm", "ids": ("Genetic Algorithm",), "extension": 3,
    "fields": (("base_block", "base_block"), ("card_block", "block")),
}
RITUAL_DAGGER_CARD_SPEC = {
    "label": "Ritual Dagger", "ids": ("Ritual Dagger", "RitualDagger"), "extension": 3,
    "fields": (("base_damage", "base_damage"), ("card_damage", "damage")),
}
GLASS_KNIFE_CARD_SPEC = {
    "label": "Glass Knife", "ids": ("Glass Knife",), "extension": 3,
    "fields": (("base_damage", "base_damage"), ("card_damage", "damage")),
}


def card_observation_rows(original, *, label, ids, extension, fields):
    game = original.get("game_state") or {}
    combat = game.get("combat_state")
    if combat is None:
        if "end" in original.get("available_commands", ()):
            raise ValueError("original combat state is missing")
        return None
    hand = combat.get("hand")
    if not isinstance(hand, list):
        raise ValueError("original combat hand is missing or invalid")
    rows = []
    for index, card in enumerate(hand):
        if not isinstance(card, dict) or card.get("id") not in ids:
            continue
        if type(game.get("observation_extension")) is not int or game["observation_extension"] < extension:
            raise ValueError(f"{label} values require observation extension {extension}")
        if any(type(card.get(origin_field)) is not int for _, origin_field in fields):
            raise ValueError(f"{label} at hand index {index} is missing {' or '.join(f[1] for f in fields)}")
        rows.append({"hand_index": index, **{cpp_field: card[origin_field] for cpp_field, origin_field in fields}})
    return rows


def card_observation_delta(original, cpp_rows, *, label, ids, extension, fields):
    expected = card_observation_rows(original, label=label, ids=ids, extension=extension, fields=fields)
    if expected is None:
        return None
    if not isinstance(cpp_rows, list):
        raise ValueError(f"C++ {label} rows are missing or invalid")
    def index_rows(rows, source):
        indexed = {}
        for row in rows:
            index = row.get("hand_index") if isinstance(row, dict) else None
            if type(index) is not int or index in indexed:
                raise ValueError(f"{source} {label} rows have an invalid or duplicate hand index")
            indexed[index] = row
        return indexed
    left, right = index_rows(expected, "original"), index_rows(cpp_rows, "C++")
    delta = []
    for index in sorted(left.keys() | right.keys()):
        if index not in left:
            delta.append(f"hand[{index}]: C++-only {label}")
            continue
        if index not in right:
            delta.append(f"hand[{index}]: original-only {label}")
            continue
        for field, _ in fields:
            want, got = left[index].get(field), right[index].get(field)
            if type(got) is not int or want != got:
                delta.append(f"hand[{index}].{field}: original {want!r}; C++ {got!r}")
    return delta


def claw_card_rows(original):
    return card_observation_rows(original, **CLAW_CARD_SPEC)


def claw_card_delta(original, cpp_rows):
    return card_observation_delta(original, cpp_rows, **CLAW_CARD_SPEC)


def genetic_block_rows(original):
    return card_observation_rows(original, **GENETIC_BLOCK_SPEC)


def genetic_block_delta(original, cpp_rows):
    return card_observation_delta(original, cpp_rows, **GENETIC_BLOCK_SPEC)


def ritual_dagger_card_rows(original):
    return card_observation_rows(original, **RITUAL_DAGGER_CARD_SPEC)


def ritual_dagger_card_delta(original, cpp_rows):
    return card_observation_delta(original, cpp_rows, **RITUAL_DAGGER_CARD_SPEC)


def glass_knife_card_rows(original):
    return card_observation_rows(original, **GLASS_KNIFE_CARD_SPEC)


def glass_knife_card_delta(original, cpp_rows):
    return card_observation_delta(original, cpp_rows, **GLASS_KNIFE_CARD_SPEC)


def require_nosl_commands(rows):
    allowed = {"cancel", "choose", "confirm", "end", "leave", "play", "potion", "proceed", "return", "skip", "state", "wait"}
    if not rows or rows[0]["command"].split()[:1] != ["start"]:
        raise ValueError("NoSL recording must start with a new run")
    for step, row in enumerate(rows[1:], 2):
        if row["command"].partition(" ")[0] not in allowed:
            raise ValueError(f"NoSL forbids {row['command']!r} at decision {step}")


def require_fixed_frame(header, expected_sha256):
    if header.get("mode") == "diagnostic" or header.get("frame_timing") != FIXED_FRAME_TIMING:
        raise ValueError("controlled replay requires a non-diagnostic fixed 60 Hz capture")
    if (len(expected_sha256) != 64 or any(c not in "0123456789abcdef" for c in expected_sha256)
            or header.get("fixed_frame_mod_sha256") != expected_sha256
            or not header.get("fixed_frame_mod_version")):
        raise ValueError("capture does not record the expected fixed-frame Mod version and SHA-256")


def require_a20_terminal(header, rows):
    require_nosl_commands(rows)
    role = header.get("character")
    first = rows[0]["original"].get("game_state") or {}
    if (header.get("ascension") != 20 or role not in ("IRONCLAD", "THE_SILENT", "DEFECT", "WATCHER") or
            rows[0]["command"].split()[1:3] != [role, "20"] or
            (first.get("class"), first.get("ascension_level"), first.get("act"), first.get("floor"),
             first.get("room_type")) != (role, 20, 1, 0, "NeowRoom")):
        raise ValueError("controlled A20 trace must begin at Neow with the recorded character")
    for i, row in enumerate(rows[1:], 1):
        result = terminal_outcome(row["original"])
        if result is None:
            continue
        rest = rows[i + 1:]
        if rest and not (len(rest) == 1 and rest[0]["command"] == "proceed" and
                         rest[0]["original"].get("in_game") is False and not rest[0]["original"].get("game_state")):
            raise ValueError("unexpected action or state after the terminal result")
        state = row["original"]["game_state"]
        act, floor = state.get("act"), state.get("floor")
        if act not in (1, 2, 3, 4) or type(floor) is not int or floor < 0:
            raise ValueError("invalid terminal result location")
        if result == "victory":
            if act not in (3, 4) or (act == 4 and floor < 56):
                raise ValueError("unexpected location for victory result")
            result = "heart_kill" if act == 4 else "act3_clear"
        return result, act, floor
    raise ValueError("no original terminal result; a prefix is not a complete A20 run")


def full_run_timing(rows, *, mode=None):
    if mode == "diagnostic":
        raise ValueError("diagnostic trace cannot be used as a full-run benchmark")
    for end, row in enumerate(rows[1:], 1):
        outcome = terminal_outcome(row["original"])
        if outcome is None:
            continue
        state = row["original"]["game_state"]
        timed = rows[1:end + 1]
        totals = []
        for key in ("original_ns", "sim_ns"):
            if any(not isinstance(r.get(key), int) or r[key] <= 0 for r in timed):
                raise ValueError(f"missing or invalid {key} for full run")
            totals.append(sum(r[key] for r in timed))
        return outcome, state["act"], state["floor"], len(timed), *totals
    raise ValueError("no original-game result screen")


def rng_views(original_frame, cpp_frame, stream):
    states = []
    for source, frame in (("original", original_frame), ("C++", cpp_frame)):
        rng = ((frame or {}).get("rng") or {}).get(stream)
        if (not isinstance(rng, dict) or type(rng.get("counter")) is not int or
                not all(isinstance(rng.get(word), str) for word in ("s0", "s1"))):
            raise ValueError(f"missing or invalid {source} {stream} RNG state")
        states.append({key: rng[key] for key in ("counter", "s0", "s1")})
    return tuple(states)


def combat_card_rng_views(original, sim):
    if (original.get("game_state") or {}).get("combat_state") is None:
        return None
    return rng_views(original.get("recorder"), sim.get("battle"), "cardRandomRng")


def calling_bell_preview(original):
    game = original.get("game_state") or {}
    screen = game.get("screen_state") or {}
    return (game.get("screen_type") == "GRID" and screen.get("confirm_up") is True and
            [card["id"] for card in screen.get("cards", ())] == ["CurseOfTheBell"])


def run_rng_views(original, sim, stream):
    game = original.get("game_state")
    if (not game or game.get("combat_state") is not None or sim["in_battle"] or
            (game["act"], game["floor"]) != (sim["act"], sim["floor"])):
        return None
    if (stream == "NeowEvent.rng" and game.get("room_type") == "NeowRoom" and game.get("choice_list") == ["talk"]
            and stream not in (original.get("recorder") or {}).get("rng", {})):
        return None  # the original creates this stream when Neow generates the reward options
    return rng_views(original.get("recorder"), sim, stream)


def play_reference_delta(original, battle, mask):
    combat = original['game_state']['combat_state']
    if battle['input_state'] != 1 or len(mask) != 146:
        raise ValueError('expected normal native combat and 146 action bits')
    order = battle['order']
    by_slot = {slot: row for row, slot in enumerate(order) if slot >= 0}
    if (len(order) != len(combat['monsters']) or len(by_slot) != sum(s >= 0 for s in order)
            or any(not -1 <= s < 5 for s in order)):
        raise ValueError('invalid monster slot-to-row mapping')
    targets = [i for i, m in enumerate(combat['monsters']) if not m['is_gone'] and not m['half_dead']]
    expected = {(h, t) for h, c in enumerate(combat['hand'])
                if 'play' in original['available_commands'] and c['is_playable']
                for t in (targets if c['has_target'] else [-1])}
    actual = set()
    for action, legal in enumerate(mask[:50]):
        if not legal:
            continue
        h, slot = divmod(action, 5)
        if h >= len(battle['hand']):
            raise ValueError(f'action {action} has no hand source')
        if battle['hand'][h]['target']:
            if slot not in by_slot:
                raise ValueError(f'action {action} has no monster row')
            actual.add((h, by_slot[slot]))
        elif slot == 0:
            actual.add((h, -1))
        else:
            raise ValueError(f'untargeted action {action} has a target slot')
    return sorted(expected - actual), sorted(actual - expected)


def combat_potion_delta(game, monster_order, mask):
    # Env.h action ABI: potion uses [50, 75), discards [75, 80).
    if len(mask) != 146 or len(game["potions"]) > 5:
        raise ValueError("unexpected potion slot count or Env::mask layout")
    targets = [i for i, m in enumerate(game["combat_state"]["monsters"])
               if not m["is_gone"] and not m.get("half_dead")]
    by_slot = {slot: i for i, slot in enumerate(monster_order) if slot >= 0}
    expected, actual = set(), set()
    for slot in range(5):
        potion = game["potions"][slot] if slot < len(game["potions"]) else None
        # CommunicationMod 1.2.1 serializes isThrown as requires_target, not targetRequired.
        targeted = (potion is not None and potion["requires_target"]
                    and potion["id"] not in ("Explosive Potion", "SmokeBomb"))
        if potion is not None and potion["can_use"]:
            expected.update(("use", slot, target) for target in (targets if targeted else [-1]))
        if potion is not None and potion["can_discard"]:
            expected.add(("discard", slot, -1))
        for target in range(5):
            if mask[50 + 5 * slot + target]:
                mapped = by_slot.get(target, -2) if targeted else (target if target else -1)
                actual.add(("use", slot, mapped))
        if mask[75 + slot]:
            actual.add(("discard", slot, -1))
    return sorted(expected - actual), sorted(actual - expected)


PLAYER_POWER_ALIASES = {"Weakened": "WEAK", "Confusion": "CONFUSED", "DexLoss": "LOSE_DEXTERITY",
                        "Flex": "LOSE_STRENGTH", "IntangiblePlayer": "INTANGIBLE", "Regeneration": "REGEN",
                        "Wraith Form v2": "WRAITH_FORM", "Hello": "HELLO_WORLD", "Repair": "SELF_REPAIR",
                        "Heatsink": "HEATSINKS", "Controlled": "MENTAL_FORTRESS", "Adaptation": "RUSHDOWN",
                        "WireheadingPower": "FORESIGHT", "EnergyDownPower": "FASTING"}


MONSTER_POWER_ALIASES = {"Anger": "ENRAGE", "Weakened": "WEAK", "Regenerate": "REGEN",
                         "Compulsive": "REACTIVE", "Life Link": "REGROW"}


def power_key(name):
    return name.upper().replace(" ", "").replace("_", "").removesuffix("POWER")


def power_views(original, cpp, aliases):
    return ({power_key(aliases.get(p["id"], p["id"])): p["amount"] for p in original},
            {power_key(name): value for name, value in cpp})


def combat_state_views(combat, battle, hand=None):
    player, sim_player = power_views(combat["player"]["powers"], battle["player"]["powers"], PLAYER_POWER_ALIASES)
    monsters, sim_monsters = {}, {}
    order = battle["order"]
    for i, m in enumerate(combat["monsters"]):
        if not m["is_gone"] and not m.get("half_dead"):
            slot = order[i] if i < len(order) else -1
            cpp = battle["monsters"][slot] if 0 <= slot < len(battle["monsters"]) else None
            monsters[i], sim_monsters[i] = power_views(m["powers"], cpp["powers"] if cpp else [], MONSTER_POWER_ALIASES)
            if cpp is None:
                sim_monsters[i] = None
    # C++ reserves -3 for curse cards; the original exports both unplayable sentinels as -2.
    cost = [c["cost"] for c in combat["hand"]]
    sim_cost = [-2 if c["cost_for_turn"] == -3 else c["cost_for_turn"] for c in (battle["hand"] if hand is None else hand)]
    counters = ("cards_discarded_this_turn", "times_damaged")
    return ({"cost": cost, "player": player, "monsters": monsters, **{k: combat[k] for k in counters}},
            {"cost": sim_cost, "player": sim_player, "monsters": sim_monsters, **{k: battle[k] for k in counters}})


def shop_action_views(original, info, mask):
    if len(mask) != 146:
        raise ValueError("unexpected Env::mask layout")
    game = original["game_state"]
    screen = game["screen_state"]
    gold = game["gold"]
    listed, expected, actual = [], [], []
    if screen["purge_available"] and screen["purge_cost"] <= gold:
        listed.append("purge")
        expected.append(("purge", 0))
    # The protocol lists affordable stock even when StorePotion.purchasePotion would do nothing.
    buy_potions = (any(p["id"] == "Potion Slot" for p in game["potions"])
                   and not any(r["id"] == "Sozu" for r in game["relics"]))
    blocked = 0
    for kind, start, width in (("card", 81, 7), ("relic", 88, 3), ("potion", 91, 3)):
        for i, row in enumerate(screen[kind + "s"]):
            if row["price"] <= gold:
                listed.append(row["name"].lower())
                if kind != "potion" or buy_potions:
                    expected.append((kind, i))
                else:
                    blocked += 1
        visible = 0
        for i in range(width):
            shown = i < len(info[kind + "s"]) and info[kind + "s"][i]["price"] >= 0
            if mask[start + i]:
                actual.append((kind, visible if shown else -1 - i))
            visible += shown
    if listed != (game.get("choice_list") or []):
        raise ValueError(f"shop choice list differs from the recorded inventory: {listed!r} vs {game.get('choice_list')!r}")
    if "leave" in original["available_commands"]:
        expected.append(("leave", 0))
    for name, idx in (("purge", 94), ("leave", 95)):
        if mask[idx]:
            actual.append((name, 0))
    actual.extend(("unexpected", i) for i in range(96, 146) if mask[i])
    return sorted(expected), sorted(actual), blocked


def combat_selection_views(original, battle, picks, mask, eligible=None):
    if len(mask) != 146:
        raise ValueError("unexpected Env::mask layout")
    game = original["game_state"]
    screen = game["screen_state"]
    commands = original["available_commands"]
    choices = [i for i in range(64) if mask[81 + i]]
    if game["screen_type"] == "HAND_SELECT":
        source = battle["hand"]
        # CommunicationMod enumerates only the remaining hand; native toggle-off is a separate operation.
        hand_slots = range(len(source)) if eligible is None else eligible
        remaining = {i: j for j, i in enumerate(i for i in hand_slots if i not in picks)}
        expected_cards, expected_picks = screen["hand"], screen["selected"]
        actual_cards = [source[i] for i in remaining]
        choices = [remaining.get(i, -1) for i in choices if i not in picks]
    elif battle.get("select_task") == "HEADBUTT":
        expected_cards, expected_picks = screen["cards"], screen["selected_cards"]
        actual_cards = source = battle["discard_pile"]
    else:
        expected_cards, expected_picks = screen["cards"], screen["selected_cards"]
        source = battle["draw_pile"][::-1]
        actual_cards = source[:len(expected_cards)]

    def cards(rows):
        return [(card["id"], card["upgrades"]) for card in rows]

    want = {"cards": cards(expected_cards), "selected": cards(expected_picks),
            "choose": list(range(len(expected_cards))) if "choose" in commands else [],
            "confirm": "confirm" in commands, "cancel": "cancel" in commands}
    actual = {"cards": cards(actual_cards), "selected": cards(source[i] for i in picks),
              "choose": choices, "confirm": bool(mask[145]), "cancel": False}
    if battle.get("select_task") == "HEADBUTT":
        slots = {c["uuid"]: i for i, c in enumerate(game["combat_state"]["discard_pile"])}
        want["discard_slots"] = [slots[c["uuid"]] for c in expected_cards]
        actual["discard_slots"] = list(range(len(source)))
    return want, actual


def macro_potion_delta(game, mask):
    if len(mask) != 146 or len(game["potions"]) > 5:
        raise ValueError("unexpected potion slots or Env::mask layout")
    expected = {50 + 5*i for i, potion in enumerate(game["potions"]) if potion["can_use"]}
    expected.update(75 + i for i, potion in enumerate(game["potions"]) if potion["can_discard"])
    actual = {i for i in range(50, 80) if mask[i]}
    return sorted(expected - actual), sorted(actual - expected)


def deck_grid_views(original, sim_state, mask, picked=None, *, library=False):
    if len(mask) != 146:
        raise ValueError("unexpected Env::mask layout")
    game = original["game_state"]
    commands = original["available_commands"]
    screen = game["screen_state"]
    deck_slots = {c["uuid"]: i for i, c in enumerate(game["deck"])}
    cards = [(-1 if library else deck_slots[c["uuid"]], c["id"], c["upgrades"]) for c in screen["cards"]]
    if "choose" in commands and len(game["choice_list"]) != len(cards):
        raise ValueError("grid choice list does not align with offered cards")
    if screen["confirm_up"] and (picked is None or not 0 <= picked < len(cards)):
        raise ValueError("cannot identify the original card under preview")
    want = {"cards": cards, "preview": picked if screen["confirm_up"] else -1,
            "choose": list(range(len(cards))) if "choose" in commands else [],
            "confirm": "confirm" in commands, "cancel": "cancel" in commands}
    if sim_state["screen"] != 4:  # ScreenState::CARD_SELECT
        return want, {"native_screen": sim_state["screen"]}
    info = sim_state["info"]
    preview = info["preview_idx"] >= 0
    got = {"cards": [(c["deck_idx"], c["card"]["id"], c["card"]["upgrades"]) for c in info["cards"]],
           "preview": info["preview_idx"], "choose": [i for i in range(64) if mask[81 + i] and not (preview and i == 0)],
           "confirm": bool(mask[145]), "cancel": bool(mask[81] if preview else mask[80])}
    return want, got


def shining_light_rows(game: dict) -> list[dict] | None:
    screen = game.get("screen_state") or {}
    if game.get("screen_type") != "EVENT" or screen.get("event_id") != "Shining Light":
        return None
    options = screen.get("options")
    if not isinstance(options, list) or len(options) not in (1, 2) or not all(isinstance(o, dict) for o in options):
        raise ValueError("invalid Shining Light options")

    # CommunicationMod numbers enabled buttons only; native actions follow displayed positions.
    choices = []
    for option in options:
        if option.get("disabled") is False:
            if type(option.get("choice_index")) is not int or option["choice_index"] != len(choices):
                raise ValueError("invalid Shining Light choice_index")
            if not isinstance(option.get("label"), str):
                raise ValueError("missing Shining Light option label")
            choices.append(option["label"].lower())
        elif option.get("disabled") is not True or "choice_index" in option:
            raise ValueError("invalid Shining Light disabled option")
    leave = options[-1]
    if leave.get("text") != "[Leave]" or leave.get("label") != "Leave" or leave["disabled"]:
        raise ValueError("invalid Shining Light Leave option")
    if game.get("choice_list") != choices:
        raise ValueError("inconsistent Shining Light choice_list")
    if len(options) == 1:
        return None  # Both choices lead to a Leave-only result page.

    enter = options[0]
    if enter["disabled"]:
        if enter.get("label") != "Locked" or enter.get("text") != "[Locked] Requires: Upgradeable Cards":
            raise ValueError("unknown Shining Light locked text")
        first = dict(option="enter", enabled=False, action=-1, lose_hp=None, upgrade_random_count=None)
    else:
        text = enter.get("text")
        match = isinstance(text, str) and re.fullmatch(r"\[Enter\] Upgrade 2 random cards\. Lose ([0-9]+) HP\.", text)
        if enter.get("label") != "Enter" or not match:
            raise ValueError("unknown Shining Light Enter text")
        first = dict(option="enter", enabled=True, action=81, lose_hp=int(match[1]), upgrade_random_count=2)
    return [first, dict(option="leave", enabled=True, action=82, lose_hp=None, upgrade_random_count=None)]


def shining_light_delta(game: dict, rows: list[dict], mask: list[int]) -> list:
    expected = shining_light_rows(game)
    if expected is None:
        raise ValueError("not a Shining Light choice page")
    if not isinstance(rows, list) or len(rows) != len(expected) or not all(isinstance(r, dict) for r in rows):
        raise ValueError("missing or invalid event_choices")
    if len(mask) != 146 or any(bit not in (0, 1) for bit in mask):
        raise ValueError("invalid action mask")
    differences = []
    for want, got in zip(expected, rows):
        for field in sorted(got.keys() - want.keys()):
            differences.append(f"{want['option']}.{field}: unexpected C++ field")
        for field, value in want.items():
            actual = got.get(field, "<missing>")
            if type(actual) is not type(value) or actual != value:
                differences.append(f"{want['option']}.{field}: original {value!r}; C++ {actual!r}")
    enabled = {row["action"] for row in expected if row["enabled"]}
    native = {a for a in range(81, 145) if mask[a]}
    if enabled != native:
        differences.append(f"original-only {sorted(enabled - native)}; C++-only {sorted(native - enabled)}")
    return differences


def read_env_observation(proc, picks=(), *, event_choices=False):
    request = {"op": "env", "a": -1, "obs": True, "multi_sel": list(picks)}
    if event_choices:
        request["event_choices"] = True
    proc.stdin.write(json.dumps(request) + "\n")
    proc.stdin.flush()
    line = proc.stdout.readline()
    if not line:
        raise ValueError("no reply to the Env::mask query")
    reply = json.loads(line)
    if not reply.get("ok") or not isinstance(reply.get("mask"), list):
        raise ValueError(f"Env::mask query failed: {reply.get('error', 'mask missing')}")
    return reply


def read_env_mask(proc, picks=()):
    return read_env_observation(proc, picks)["mask"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--expect-steps", type=int, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--full-run", action="store_true", help="require an original result screen and print live timings")
    mode.add_argument("--check-combat-card-rng", action="store_true",
                      help="also compare the recorded combat card RNG counter and both state words")
    mode.add_argument("--check-all-rng", action="store_true", help="compare the 14 recorded seeded streams at aligned combat and non-combat decisions")
    mode.add_argument("--check-combat-rng", action="append", default=[], metavar="STREAM", choices=SEEDED_RNG,
                      help="compare a combat stream at turn and selection decisions (repeatable)")
    mode.add_argument("--check-run-rng", action="append", default=[], metavar="STREAM",
                      choices=SEEDED_RNG,
                      help="compare a recorded RNG stream outside combat (repeatable)")
    parser.add_argument('--check-play-refs', action='store_true', help='compare normal combat play sources and visible target rows')
    parser.add_argument("--check-combat-potions", action="store_true",
                        help="compare battle potion use, targets and discards with the native Env mask")
    parser.add_argument("--check-combat-select", action="store_true",
                        help="require matching candidate slots, picks, confirmation and potion actions on sampled combat selection pages")
    parser.add_argument("--check-macro-potions", action="store_true", help="compare potion use and discard on aligned maps/shops, non-combat grids and the A20 boss intermission")
    parser.add_argument("--check-deck-grid", action="store_true", help="check candidates, preview and confirmation on supported deck and reward grids")
    parser.add_argument("--check-shining-light", action="store_true",
                        help="compare Shining Light's visible opening choices, HP cost, upgrade count and choice mask")
    parser.add_argument("--check-claw-damage", action="store_true",
                        help="compare visible Claw base/current damage on schema 2 combat frames")
    parser.add_argument("--check-genetic-block", action="store_true",
                        help="compare visible Genetic Algorithm base/current block on schema 3 combat frames")
    parser.add_argument("--check-ritual-dagger", action="store_true",
                        help="compare visible Ritual Dagger base/current damage on schema 3 combat frames")
    parser.add_argument("--check-glass-knife", action="store_true",
                        help="compare visible Glass Knife base/current damage on schema 3 combat frames")
    parser.add_argument("--check-shop-actions", action="store_true",
                        help="compare legal purchases, purge and leave with the native Env mask")
    parser.add_argument("--check-combat-state", action="store_true",
                        help="compare visible combat costs, all player/monster powers and relic counters on turns and selection pages")
    parser.add_argument("--require-fixed-frame-sha256", help="require a forward-only 60 Hz capture with this Mod hash")
    parser.add_argument("--require-a20-terminal", action="store_true",
                        help="require a controlled A20 original from Neow through a terminal result, independent of timing")
    parser.add_argument("--toolkit", type=Path, required=True)
    parser.add_argument("--replay", type=Path, default=Path("build/sts_replay"))
    args = parser.parse_args()
    if args.expect_steps < 1:
        parser.error("--expect-steps must be positive")
    if args.require_a20_terminal and args.require_fixed_frame_sha256 is None:
        parser.error("--require-a20-terminal requires --require-fixed-frame-sha256")
    open_trace = gzip.open if args.trace.suffix == ".gz" else open
    with open_trace(args.trace, "rt", encoding="utf-8") as trace:
        header, rows = read_recording(trace, args.expect_steps)
    try:
        if args.require_fixed_frame_sha256 is not None:
            require_fixed_frame(header, args.require_fixed_frame_sha256)
            if args.require_a20_terminal:
                controlled_result = require_a20_terminal(header, rows)
            else:
                require_nosl_commands(rows)
        if args.full_run:
            outcome, act, floor, steps, original_ns, sim_ns = full_run_timing(rows, mode=header.get("mode"))
            require_nosl_commands(rows)
    except ValueError as exc:
        parser.error(str(exc))
    sys.path.insert(0, str(args.toolkit.resolve()))
    os.environ["STS_REPLAY_EXE"] = str(args.replay.resolve())
    from verify.lightspeed_adapter import EVENT, FILTERED_HAND_TASKS, MULTI_TASKS, _eligible
    from verify.replay import SimStop, diff
    from .oracle_adapter import A20Adapter, BOSS_INTERMISSION, CALLING_BELL_CONFIRM, CONFIRM_SINGLE_HAND

    sim = A20Adapter(sections=("run", "combat"))
    try:
        sim.reset(simulator_header(header))
        rng_frames = potion_frames = select_frames = shop_frames = blocked_potion_frames = state_frames = 0
        deck_grid_frames = combat_rng_frames = 0
        macro_counts = {"map/shop": 0, "grid": 0, "boss intermission": 0}
        first_boss_floor = None
        combat_streams = SEEDED_RNG if args.check_all_rng else tuple(dict.fromkeys(args.check_combat_rng))
        event_pages = shining_light_pages = 0
        play_frames = 0
        preview_checks = []
        if args.check_claw_damage:
            preview_checks.append({
                "label": "Claw", "message": "Claw value", "flag": "claw_previews",
                "observation": sim.claw_preview_observation, "rows": claw_card_rows, "delta": claw_card_delta,
                "empty": "no comparable Claw values in the recording"})
        if args.check_genetic_block:
            preview_checks.append({
                "label": "Genetic Algorithm", "message": "Genetic Algorithm block value",
                "flag": "genetic_previews", "observation": sim.genetic_preview_observation,
                "rows": genetic_block_rows, "delta": genetic_block_delta,
                "empty": "no comparable Genetic Algorithm block values in the recording"})
        if args.check_ritual_dagger:
            preview_checks.append({
                "label": "Ritual Dagger", "message": "Ritual Dagger value",
                "flag": "ritual_dagger_previews", "observation": sim.ritual_dagger_preview_observation,
                "rows": ritual_dagger_card_rows, "delta": ritual_dagger_card_delta,
                "empty": "no comparable Ritual Dagger values in the recording"})
        if args.check_glass_knife:
            preview_checks.append({
                "label": "Glass Knife", "message": "Glass Knife value",
                "flag": "glass_knife_previews", "observation": sim.glass_knife_preview_observation,
                "rows": glass_knife_card_rows, "delta": glass_knife_card_delta,
                "empty": "no comparable Glass Knife values in the recording"})
        preview_counts = {check["label"]: {"frames": 0, "rows": 0} for check in preview_checks}
        game = {}
        bottle_grid = False
        event_id = None
        picked = None
        run_rng_counts = dict.fromkeys(SEEDED_RNG if args.check_all_rng else args.check_run_rng, 0)
        run_rng_diffs = {}
        for row in rows:
            try:
                sim_state = sim.step_recorded(rows, row)
                delta = projected_delta(row["original"], sim, sim_state)
            except SimStop as exc:
                delta = [["adapter", str(exc)]]
            where = f"{row['step']} ({row['command']})"
            if delta:
                print(f"First difference at {where}: {delta[0]}")
                return 1
            original_reply = row["original"]
            screen = (original_reply.get("game_state") or {}).get("screen_type")
            normal_combat = "end" in original_reply.get("available_commands", ()) and "combat" in sim_state
            if args.check_play_refs and 'end' in original_reply.get('available_commands', ()):
                try:
                    missing, extra = play_reference_delta(original_reply, sim.st['battle'], read_env_mask(sim.proc))
                except (KeyError, ValueError) as exc:
                    parser.error(f'decision {where}: {exc}')
                if missing or extra:
                    print(f'First play reference difference at {where}: original-only {missing}; C++-only {extra}')
                    return 1
                play_frames += 1
            for check in preview_checks:
                if not normal_combat:
                    continue
                try:
                    original_rows = check["rows"](original_reply)
                    state_before_query = sim.st
                    preview_reply = check["observation"]()
                    differences = check["delta"](original_reply, preview_reply.get(check["flag"]))
                except (KeyError, ValueError, SimStop) as exc:
                    parser.error(f"decision {where}: {exc}")
                if preview_reply.get("state") != state_before_query:
                    print(f"{check['label']} read-only request changed state at {where}")
                    return 1
                if differences:
                    print(f"First {check['message']} difference at {where}: {differences[0]}")
                    return 1
                if original_rows or preview_reply[check["flag"]]:
                    counts = preview_counts[check["label"]]
                    counts["frames"] += 1
                    counts["rows"] += len(original_rows)
            original_selection = screen in ("HAND_SELECT", "GRID", "CARD_REWARD") and (original_reply.get("game_state") or {}).get("combat_state") is not None
            selecting = original_selection and "combat" in sim_state and sim.st["battle"]["input_state"] == 2
            if original_selection and not selecting and (args.check_combat_select or args.check_combat_state or args.check_combat_potions or combat_streams):
                print(f"Unaligned combat selection at {where}: original {screen}, C++ input {(sim.st.get('battle') or {}).get('input_state')}")
                return 1
            if combat_streams and (normal_combat or selecting):
                for stream in combat_streams:
                    try:
                        owner = sim.st["battle"] if stream in COMBAT_LOCAL_RNG else sim.st
                        ref, got = rng_views(original_reply.get("recorder"), owner, stream)
                    except ValueError as exc:
                        parser.error(f"decision {where}: {exc}")
                    if ref != got:
                        print(f"First combat {stream} difference at {where}: original {ref}; C++ {got}")
                        return 1
                combat_rng_frames += 1
            if args.check_combat_state and (normal_combat or selecting):
                try:
                    battle = sim.st["battle"]
                    hand = None
                    if screen == "HAND_SELECT":
                        slots = _eligible(battle) if battle["select_task"] in FILTERED_HAND_TASKS else range(len(battle["hand"]))
                        hand = [battle["hand"][i] for i in slots if i not in sim.hand_sel]
                    views = combat_state_views(original_reply["game_state"]["combat_state"], battle, hand)
                except KeyError as exc:
                    parser.error(f"decision {where}: missing combat field {exc}")
                result = diff(*views, path="/combat_state")
                relics = original_reply["game_state"]["relics"], sim.st["relics"]
                result.extend(diff(*[[(r["id"], r["counter"]) for r in group] for group in relics], path="/shown_relics"))
                if result:
                    print(f"First combat state difference at {where}: {result[0]}")
                    return 1
                state_frames += 1
            if args.check_combat_potions and (normal_combat or selecting):
                # Target slots follow the simulator's monster order, including on nested selection screens.
                try:
                    original_only, cpp_only = combat_potion_delta(original_reply["game_state"], sim.st["battle"]["order"],
                                                                 read_env_mask(sim.proc))
                except (KeyError, ValueError) as exc:
                    parser.error(f"decision {where}: {exc}")
                if original_only or cpp_only:
                    print(f"First combat potion difference at {where}: original-only {original_only}; C++-only {cpp_only}")
                    return 1
                potion_frames += 1
            previous_game = game
            game = original_reply.get("game_state") or {}
            screen = game.get("screen_type")
            if args.check_deck_grid and previous_game.get("screen_type") != "GRID":
                rewards = (previous_game.get("screen_state") or {}).get("rewards", [])
                cmd = row["command"].split()
                idx = int(cmd[1]) if len(cmd) == 2 and cmd[0] == "choose" and cmd[1].isdecimal() else -1
                bottle_grid = (screen == "GRID" and previous_game.get("screen_type") == "COMBAT_REWARD" and
                               0 <= idx < len(rewards) and rewards[idx].get("relic", {}).get("id") == "Bottled Tornado")
            if screen != "GRID":
                event_id = (game.get("screen_state") or {}).get("event_id")
            if args.check_shining_light:
                native_intro = (sim.st or {}).get("screen") == EVENT and sim.st.get("cur_event") == "Shining Light"
                try:
                    if native_intro:
                        if (screen != "EVENT" or event_id != "Shining Light" or
                                (game.get("act"), game.get("floor")) != (sim.st["act"], sim.st["floor"])):
                            raise ValueError("unaligned Shining Light decision")
                        reply = read_env_observation(sim.proc, event_choices=True)
                        result = shining_light_delta(game, reply.get("event_choices"), reply["mask"])
                        if result:
                            print(f"First Shining Light difference at {where}: {'; '.join(result)}")
                            return 1
                        shining_light_pages += 1
                    elif shining_light_rows(game) is not None:
                        raise ValueError("C++ missing Shining Light decision")
                except (KeyError, ValueError) as exc:
                    parser.error(f"decision {where}: {exc}")
            if args.check_macro_potions:
                group = None
                if screen in ("MAP", "SHOP_SCREEN") and sim.st["screen"] == {"MAP": 5, "SHOP_SCREEN": 8}[screen] and (game["act"], game["floor"]) == (sim.st["act"], sim.st["floor"]):
                    group = "map/shop"
                elif screen == "GRID" and not game.get("combat_state"):
                    group = "grid"
                    if sim.st["screen"] not in (4, CALLING_BELL_CONFIRM):
                        print(f"Unaligned non-combat grid at {where}: C++ screen {sim.st['screen']}")
                        return 1
                elif screen == "COMPLETE" and header["ascension"] == 20 and game["act"] == 3 and game["room_type"] == "MonsterRoomBoss":
                    if first_boss_floor is None:
                        first_boss_floor = game["floor"]
                    if game["floor"] == first_boss_floor:
                        group = "boss intermission"
                        if (sim.st["screen"], sim.st["floor"]) != (BOSS_INTERMISSION, first_boss_floor):
                            print(f"Unaligned first Act III boss at {where}: C++ screen {sim.st['screen']}, floor {sim.st['floor']}")
                            return 1
                if group:
                    missing, extra = macro_potion_delta(game, read_env_mask(sim.proc))
                    if missing or extra:
                        print(f"First macro potion difference at {where} ({screen}): original-only {missing}; C++-only {extra}")
                        return 1
                    macro_counts[group] += 1
            if args.check_deck_grid and screen == "EVENT" and event_id in EVENT_GRID_OPTIONS:
                labels = EVENT_GRID_OPTIONS[event_id]
                mask = read_env_mask(sim.proc)
                want = [labels.index(label) for label in game["choice_list"]]
                got = [i for i in range(64) if mask[81 + i]]
                if sim.st["screen"] != 1 or want != got:
                    print(f"First event page difference at {where} ({event_id}): original options {want}; "
                          f"C++ screen {sim.st['screen']}, options {got}")
                    return 1
                event_pages += 1
            if args.check_deck_grid and calling_bell_preview(original_reply):
                mask = read_env_mask(sim.proc)
                choices = [i for i in range(80, 146) if mask[i]]
                if (sim.st["screen"] != CALLING_BELL_CONFIRM or choices != [145] or
                        set(original_reply["available_commands"]) & {"choose", "confirm", "cancel"} != {"confirm"}):
                    print(f"First Calling Bell confirmation difference at {where}: C++ screen {sim.st['screen']}, actions {choices}")
                    return 1
                deck_grid_frames += 1
            elif args.check_deck_grid and screen == "GRID":
                game = original_reply["game_state"]
                grid = game["screen_state"]
                if (event_deck_grid(game, event_id) or bottle_grid or event_id in ("The Library", "Duplicator") or
                        (game["room_type"] == "NeowRoom" and (grid["for_transform"] or grid["for_upgrade"])) or
                        (game["room_type"] == "RestRoom" and grid["for_upgrade"]) or
                        (game["room_type"] == "ShopRoom" and grid["for_purge"])) and grid["num_cards"] == 1:
                    if not grid["confirm_up"]:
                        picked = None
                    elif row["command"].startswith("choose "):
                        picked = int(row["command"].split()[1])
                    try:
                        expected, actual = deck_grid_views(original_reply, sim.st, read_env_mask(sim.proc), picked,
                                                           library=event_id == "The Library")
                    except (IndexError, KeyError, ValueError) as exc:
                        parser.error(f"decision {where}: {exc}")
                    differences = diff(expected, actual, path="/deck_grid")
                    if differences:
                        print(f"First deck grid difference at {where}: {differences[0]}")
                        return 1
                    deck_grid_frames += 1
            if args.check_shop_actions and screen == "SHOP_SCREEN":
                try:
                    expected, actual, blocked = shop_action_views(original_reply, sim.st["info"], read_env_mask(sim.proc))
                except (KeyError, ValueError) as exc:
                    parser.error(f"decision {where}: {exc}")
                if expected != actual:
                    print(f"First shop action difference at {where}: original-only {sorted(set(expected) - set(actual))}; "
                          f"C++-only {sorted(set(actual) - set(expected))}")
                    return 1
                shop_frames += 1
                blocked_potion_frames += blocked > 0
            if args.check_combat_select and selecting and screen == "CARD_REWARD":
                offer = game["screen_state"]
                expected = list(range(len(offer["cards"]))) if "choose" in original_reply["available_commands"] else []
                if "skip" in original_reply["available_commands"]:
                    expected.append(3)
                mask = read_env_mask(sim.proc)
                actual = [i for i in range(65) if mask[81 + i]]
                if expected != actual:
                    print(f"First combat offer action difference at {where}: original {expected}; C++ {actual}")
                    return 1
                select_frames += 1
            if args.check_combat_select and (screen == "HAND_SELECT" or (screen == "GRID" and game.get("combat_state"))):
                battle = sim.st.get("battle") or {}
                task = battle.get("select_task")
                if screen == "HAND_SELECT" and (task in MULTI_TASKS or task in CONFIRM_SINGLE_HAND):
                    picks = sim.hand_sel
                elif screen == "GRID" and task == "HEADBUTT":
                    picks = []  # a single pick resolves immediately
                elif screen == "GRID" and task == "SCRY":
                    picks = sim.pile_sel
                else:
                    picks = None
                if picks is None:
                    print(f"Unsupported combat selection at {where}: {screen}, C++ task {task}")
                    return 1
                else:
                    try:
                        mask = read_env_mask(sim.proc, picks)
                        eligible = _eligible(battle) if task in FILTERED_HAND_TASKS else None
                        result = diff(*combat_selection_views(original_reply, battle, picks, mask, eligible), path="/combat_selection")
                        game = original_reply["game_state"]
                        result.extend(diff(*power_views(game["combat_state"]["player"]["powers"], battle["player"]["powers"], PLAYER_POWER_ALIASES),
                                           path="/selection_player_powers"))
                        missing, extra = combat_potion_delta(game, battle["order"], mask)
                        if missing or extra:
                            print(f"First selection potion difference at {where}: original-only {missing}; C++-only {extra}")
                            return 1
                    except (KeyError, IndexError, ValueError) as exc:
                        parser.error(f"decision {where}: {exc}")
                    if result:
                        print(f"First combat selection difference at {where} ({task}): {result[0]}")
                        return 1
                    select_frames += 1
            for stream in run_rng_counts:
                try:
                    views = run_rng_views(original_reply, sim.st, stream)
                except (KeyError, ValueError) as exc:
                    parser.error(f"decision {where}: {exc}")
                if views is not None:
                    run_rng_counts[stream] += 1
                    if views[0] != views[1]:
                        run_rng_diffs.setdefault(stream, (where, *views))
            if args.check_combat_card_rng:
                try:
                    states = combat_card_rng_views(row["original"], sim.st)
                except ValueError as exc:
                    parser.error(f"decision {where}: {exc}")
                if states is not None:
                    original, actual = states
                    if original != actual:
                        print(f"First combat card RNG difference at {where}: original {original}; C++ {actual}")
                        return 1
                    rng_frames += 1
        for stream, count in run_rng_counts.items():
            if not count:
                parser.error(f"no comparable non-combat RNG frames for {stream}")
        if args.check_combat_card_rng and not rng_frames:
            parser.error("no combat card RNG samples in the recording")
        if args.check_play_refs:
            if not play_frames:
                parser.error('no comparable normal combat frames in the recording')
            print(f'Play references match in {play_frames} normal combat frames')
        if args.check_combat_potions and not potion_frames:
            parser.error("no comparable combat potion frames in the recording")
        if args.check_combat_select and not select_frames:
            parser.error("no comparable combat selection frames")
        if combat_streams and not combat_rng_frames:
            parser.error("no comparable combat RNG frames")
        if args.check_macro_potions and not any(macro_counts.values()):
            parser.error("no comparable non-combat potion frames")
        if args.check_deck_grid and not deck_grid_frames:
            parser.error("no supported deck grid frames")
        if args.check_shining_light and not shining_light_pages:
            parser.error("no Shining Light initial pages in the recording")
        for check in preview_checks:
            if not preview_counts[check["label"]]["frames"]:
                parser.error(check["empty"])
        if args.check_shop_actions and not shop_frames:
            parser.error("no comparable shop frames in the recording")
        if args.check_combat_state and not state_frames:
            parser.error("no comparable combat state frames in the recording")
        scope = " (visible projection)" if run_rng_diffs else ""
        print(f"{header['character']} A{header['ascension']} seed {header['seed']}: {len(rows)} recorded decisions match{scope}")
        if combat_streams:
            print(f"Combat RNG {', '.join(combat_streams)} matches in {combat_rng_frames} combat turn/selection frames")
        if args.check_macro_potions:
            print(f"Non-combat potion masks match (frames): {macro_counts}")
        if args.check_deck_grid:
            print(f"Supported deck grid choices match in {deck_grid_frames} frames; {event_pages} event pages match")
        if args.check_shining_light:
            print(f"Shining Light initial pages matched: {shining_light_pages}")
        if args.check_claw_damage:
            counts = preview_counts["Claw"]
            print(f"Claw base/current damage matched: {counts['rows']} rows in {counts['frames']} frames")
        if args.check_genetic_block:
            counts = preview_counts["Genetic Algorithm"]
            print(f"Genetic Algorithm base/current block matched: {counts['rows']} rows in {counts['frames']} frames")
        if args.check_ritual_dagger:
            counts = preview_counts["Ritual Dagger"]
            print(f"Ritual Dagger base/current damage matched: {counts['rows']} rows in {counts['frames']} frames")
        if args.check_glass_knife:
            counts = preview_counts["Glass Knife"]
            print(f"Glass Knife base/current damage matched: {counts['rows']} rows in {counts['frames']} frames")
        if args.check_shop_actions:
            print(f"Shop actions match in {shop_frames} frames; {blocked_potion_frames} list blocked potion purchases")
        if args.check_combat_state:
            print(f"Combat costs, powers, relic counters and discard/damage counters match in {state_frames} recorded frames")
        if args.check_combat_potions:
            print(f"Combat potion mask matches in {potion_frames} recorded combat frames")
        if args.check_combat_select:
            print(f"Combat selection matches in {select_frames} frames")
        if args.check_combat_card_rng:
            print(f"Combat card RNG matches in {rng_frames} recorded combat frames")
        for stream, count in run_rng_counts.items():
            if stream in run_rng_diffs:
                where, expected, actual = run_rng_diffs[stream]
                print(f"First {stream} RNG difference at {where}: original {expected}; C++ {actual} ({count} sampled frames)")
            else:
                print(f"{stream} RNG matches in {count} recorded non-combat frames")
        if args.require_a20_terminal and not run_rng_diffs:
            result, final_act, final_floor = controlled_result
            print(f"Controlled A20 terminal: {result}, act {final_act}, floor {final_floor}")
        if args.full_run:
            print(f"Full run: {outcome}, act {act}, floor {floor}, {steps} timed commands")
            print(f"Original {original_ns / 1e9:.3f} s, C++ replay {sim_ns / 1e9:.4f} s, {original_ns / sim_ns:,.0f}×")
        return int(bool(run_rng_diffs))
    finally:
        sim.close()


if __name__ == "__main__":
    sys.exit(main())
