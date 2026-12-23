"""Compare a recorded original-game run against the simulator on Linux."""

import argparse
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import zipfile


COMMUNICATION_MOD_VERSION = "1.2.1-apollo.6"
OBSERVATION_EXTENSION = 5
SUPPORTED_OBSERVATION_EXTENSIONS = {1, 2, 3, 4, 5}
FIXED_FRAME_MOD_ID = "sts-fixed-60hz"
FIXED_FRAME_TIMING = "fixed_60hz"
FIXED_FRAME_MARKER = "[sts-fixed-60hz] active delta=0x1.111112p-6 raw=0x1.111112p-6"


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as artifact:
        for block in iter(lambda: artifact.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def mod_manifest(path):
    with zipfile.ZipFile(path) as jar:
        return json.loads(jar.read("ModTheSpire.json"))


def fixed_frame_header(path, expected_sha256):
    digest = sha256_file(path)
    if digest != expected_sha256:
        raise ValueError(f"{path}: expected fixed-frame Mod SHA-256 {expected_sha256}, got {digest}")
    manifest = mod_manifest(path)
    if manifest.get("modid") != FIXED_FRAME_MOD_ID or not manifest.get("version"):
        raise ValueError(f"{path}: expected a versioned {FIXED_FRAME_MOD_ID} manifest")
    return {"frame_timing": FIXED_FRAME_TIMING, "fixed_frame_mod_sha256": digest,
            "fixed_frame_mod_version": manifest["version"]}


def verify_fixed_frame_startup(log, expected_mods):
    block = re.search(r"^Mod list:\n((?: - [^\n]+\n)+)\n", log, re.M)
    expected_lines = sorted(f" - {mod} ({version})" for mod, version in expected_mods.items())
    if not block or sorted(block[1].splitlines()) != expected_lines:
        raise ValueError("loaded mods do not match the pinned fixed-frame mod list")
    if FIXED_FRAME_MARKER not in log.splitlines():
        raise ValueError("original game did not report an active 1/60 s clock hook")


def validate_observation_extension(original, *, required=None):
    if not original.get("in_game"):
        return
    state = original.get("game_state") or {}
    keys, node = state.get("keys"), state.get("emerald_node")
    extension = state.get("observation_extension")
    if required is not None and extension != required:
        raise ValueError(f"expected original observation extension {required}, got {extension!r}")
    if (type(extension) is not int or extension not in SUPPORTED_OBSERVATION_EXTENSIONS or not isinstance(keys, dict)
            or any(type(keys.get(key)) is not bool for key in ("ruby", "emerald", "sapphire"))
            or not isinstance(node, dict)
            or (node and any(type(node.get(axis)) is not int for axis in ("x", "y")))):
        raise ValueError("original communication state is missing the required key/map observation fields")
    combat = state.get("combat_state")
    if combat is not None and (combat.get("player") or {}).get("stance") not in ("Neutral", "Calm", "Wrath", "Divinity"):
        raise ValueError("original communication state is missing a valid combat stance")
    if state["observation_extension"] >= 2 and combat is not None:
        hand = combat.get("hand")
        if (not isinstance(hand, list) or any(not isinstance(card, dict) or
                type(card.get("base_damage")) is not int or type(card.get("damage")) is not int for card in hand)):
            raise ValueError("original communication state is missing required card damage fields")
        if extension >= 3 and any(type(card.get("base_block")) is not int or type(card.get("block")) is not int for card in hand):
            raise ValueError("original communication state is missing required card block fields")
        if extension >= 4 and (any(type(card.get('retain')) is not bool for card in hand) or
                any(type(combat['player'].get(k)) is not int for k in ('lightning', 'frost'))):
            raise ValueError('missing retain or orb counts')
    if extension >= 4:
        if any(type(p.get('potency')) is not int for p in state['potions']):
            raise ValueError('missing potion potency')
        if state.get('screen_type') == 'HAND_SELECT':
            selected_click_commands(state['screen_state'])
    screen = state.get('screen_state') or {}
    if extension >= 5 and screen.get('event_id') == 'Match and Keep!' and len(screen['options']) > 1:
        match_face_up(screen)


def match_face_up(screen):
    # A matched pair disappears together. Only an outstanding first pick leaves an odd number of options.
    cards = screen.get('match_face_up')
    if not isinstance(cards, list) or len(cards) != len(screen['options']) % 2:
        raise ValueError('missing or unexpected face-up card')
    if not cards:
        return None
    card = cards[0]
    if (not isinstance(card, dict) or type(card.get('position')) is not int or not 0 <= card['position'] < 12
            or not isinstance(card.get('id'), str) or not card['id']):
        raise ValueError('invalid face-up card')
    return card


def selected_click_commands(screen):
    points = screen.get('selected_clicks')
    if (not isinstance(points, list) or len(points) != len(screen['selected']) or
            any(not isinstance(p, list) or len(p) != 2 or any(type(v) is not int or not 0 < v < 8192 for v in p)
                for p in points) or len(set(map(tuple, points))) != len(points)):
        raise ValueError('invalid or ambiguous selected card click coordinates')
    return [f'click left {x} {y}' for x, y in points]


def omamori_charges(state):
    return next((max(0, relic["counter"]) for relic in state.get("relics", ()) if relic["id"] == "Omamori"), 0)


def _wait_for_reward(after, refresh, settled, description):
    for attempt in range(31):
        if settled(after["game_state"]):
            return after
        if attempt < 30:
            after = refresh()
    raise RuntimeError(f"original {description} after 30 state refreshes")


def await_ready(reply, refresh):
    # A screen change can precede CM's input-ready signal. Poll state, never resend the action.
    previous = None
    for attempt in range(61):
        if attempt:
            reply = refresh()
        if reply.get('ready_for_command') is not True:
            reason = 'did not signal ready_for_command'
            previous = None
            continue
        game = reply.get('game_state') or {}
        if game.get('observation_extension') not in (4, 5):
            return reply
        combat = game.get('combat_state') or {}
        hidden = any(r['id'] == 'Runic Dome' for r in game.get('relics', ()))
        if not hidden and game.get('screen_type') == 'NONE' and any(
                m.get('intent') == 'DEBUG' and not m.get('is_gone') and not m.get('half_dead')
                for m in combat.get('monsters', ())):
            reason = 'monster intent did not settle'
            previous = None
            continue
        screen = game.get('screen_state') or {}
        if game.get('screen_type') != 'HAND_SELECT' or not screen.get('selected'):
            return reply
        # CM is ready while the selected cards are still moving out of the hand.
        current = ([c['uuid'] for c in screen['selected']], screen.get('selected_clicks'))
        if current == previous:
            return reply
        previous = current
        reason = 'selected card positions did not settle'
    raise RuntimeError(f'original {reason}')


def settle_card_reward(before, command, after, refresh):
    prior = before.get("game_state") or {}
    verb, _, index = command.partition(" ")
    next_state = after.get("game_state") or {}
    screen = next_state.get("screen_type")
    neow_event = screen == "EVENT" and prior.get("room_type") == "NeowRoom"
    selected = int(index) if verb == "choose" and index.isdecimal() else None
    choices = prior.get("choice_list") or ()
    if prior.get("screen_type") == "COMBAT_REWARD" and selected is not None and selected < len(choices):
        # RewardItem removes the reward before ObtainKeyEffect sets the visible key flag.
        key = {"sapphire_key": "sapphire", "emerald_key": "emerald"}.get(choices[selected])
        if key and (prior.get("keys") or {}).get(key) is False:
            return _wait_for_reward(after, refresh, lambda game: (game.get("keys") or {}).get(key) is True,
                                    f"{key} key did not settle")
    neow_rare = (neow_event and prior.get("screen_type") == "EVENT" and selected is not None and
                 selected < len(choices) and choices[selected] == "obtain a random rare card")
    options = prior.get("screen_state") or {}
    event_id = options.get("event_id")
    event_curse = (prior.get("screen_type") == screen == "EVENT" and selected == 0 and
                   ((event_id == "Golden Idol" and len(options.get("options", ())) == 3) or
                    (event_id == "Liars Game" and choices == ["continue"] and
                     next_state.get("choice_list") == ["leave"])) and
                   not omamori_charges(prior))
    transform = (screen == "EVENT" and command == "confirm" and prior.get("screen_type") == "GRID" and
                 options.get("for_transform") and
                 (neow_event or (next_state.get("screen_state") or {}).get("event_id") == "Transmorgrifier"))
    # On a second flip a match removes one more choice, a miss restores the first one.
    matched_pair = (event_id == 'Match and Keep!' and selected is not None and options.get('match_face_up') and
                    len((next_state.get('screen_state') or {}).get('options', ())) == len(options['options']) - 1)
    if transform:
        size = len(prior["deck"])
    elif matched_pair or neow_rare or event_curse or (prior.get("screen_type") == "CARD_REWARD" and selected is not None and
                                    selected < len(options.get("cards", ())) and
                       (screen == "COMBAT_REWARD" or neow_event)):
        size = len(prior["deck"]) + 1
    else:
        return after
    # The original closes the selection screen before ShowCardAndObtainEffect inserts the card.
    charges = omamori_charges(prior) if transform or matched_pair else 0
    def in_deck(frame):
        blocked = max(0, charges - omamori_charges(frame)) if charges else 0
        return len(frame["deck"]) >= size - blocked

    return _wait_for_reward(after, refresh, in_deck, "reward card did not reach the deck")


def next_scripted_command(before, command, after, proposed):
    gs = after.get("game_state") or {}
    if command == "leave" and gs.get("screen_type") == "SHOP_ROOM" and "proceed" in after.get("available_commands", ()):
        return "proceed"
    if (command == "skip" and (before.get("game_state") or {}).get("screen_type") == "CARD_REWARD" and
            gs.get("screen_type") == "COMBAT_REWARD" and "proceed" in after.get("available_commands", ()) and
            [r["reward_type"] for r in gs["screen_state"]["rewards"]] == ["CARD"]):
        # Closing the offer leaves it in the original's reward list; do not keep reopening it.
        return "proceed"
    return proposed


def prepare_game(args, root):
    game = root / "game"
    game.mkdir()
    (game / "mods").mkdir()
    (game / "tmp").mkdir()
    (game / "jre").symlink_to(args.java.resolve().parent.parent, target_is_directory=True)
    target = json.loads((args.toolkit / "TARGET.json").read_text())["files"]
    for key, src, dst in (
        ("desktop-1.0.jar", args.game / "desktop-1.0.jar", "desktop-1.0.jar"),
        ("ModTheSpire", args.workshop / "1605060445/ModTheSpire.jar", "ModTheSpire.jar"),
        ("BaseMod", args.workshop / "1605833019/BaseMod.jar", "mods/BaseMod.jar"),
        ("CommunicationMod", args.communication_mod, "mods/CommunicationMod.jar"),
    ):
        dest = game / dst
        shutil.copyfile(src, dest)
        expected_sha = target[key]["sha256"]
        if key == "CommunicationMod" and args.communication_mod_sha256:
            expected_sha = args.communication_mod_sha256
            manifest = mod_manifest(dest)
            if (manifest.get("modid"), manifest.get("version")) != ("CommunicationMod", COMMUNICATION_MOD_VERSION):
                raise ValueError(f"{src}: expected CommunicationMod {COMMUNICATION_MOD_VERSION}")
        if sha256_file(dest) != expected_sha:
            raise ValueError(f"{src}: SHA-256 does not match the pinned {key}")
    (game / "steam_appid.txt").write_text("646570\n")
    config = root / "sts.config.json"
    config.write_text(json.dumps({"steam_game_dir": str(args.game), "steam_workshop_dir": str(args.workshop),
                                  "truth_dir": str(root)}))
    subprocess.run([sys.executable, "-m", "oracle.make_profile", "--name", "unlocked_act4", "--act4"],
                   cwd=args.toolkit, env={**os.environ, "STS_CONFIG": str(config)}, check=True)
    shutil.copytree(root / "profiles/unlocked_act4", game, dirs_exist_ok=True)
    return game


def exchange(conn, reader, seq, command):
    conn.sendall((json.dumps({"t": "cmd", "seq": seq, "cmd": command}) + "\n").encode())
    events = {event["t"]: event for event in (json.loads(reader.readline()), json.loads(reader.readline()))}
    if (events.keys() != {"sent", "game"} or events["sent"]["seq"] != seq or
            events["game"]["n"] <= events["sent"]["n_before"]):
        raise RuntimeError(f"unexpected reply to {command!r}: {events.keys()}")
    state = json.loads(events["game"]["line"])
    if "error" in state:
        raise RuntimeError(f"original rejected {command!r}: {state['error']}")
    return state


def exchange_until(conn, reader, requests, command, settled, *, polls=5, pushed=False):
    # With a pushed reply, a parallel state request can leave a stale response for the next action.
    if pushed:
        state = exchange(conn, reader, next(requests), command)
        if not settled(state.get('game_state') or {}):
            raise RuntimeError(f"unexpected pushed state after {command!r}")
        return state

    def receive():
        event = json.loads(reader.readline())
        if event["t"] == "game" and "error" in (reply := json.loads(event["line"])):
            raise RuntimeError(f"original rejected {command!r}: {reply['error']}")
        if event["t"] not in ("sent", "game"):
            raise RuntimeError(f"unexpected reply during {command!r}: {event['t']}")
        return event

    def send(verb):
        seq = next(requests)
        conn.sendall((json.dumps({"t": "cmd", "seq": seq, "cmd": verb}) + "\n").encode())
        while (event := receive())["t"] == "game":
            pass  # a late game reply cannot stand in for the relay's acknowledgment
        if event["seq"] != seq:
            raise RuntimeError(f"unexpected relay acknowledgment during {verb!r}")
        return event["n_before"]

    send(command)
    # An action that keeps the selection screen open may not trigger a pushed state.
    for _ in range(polls):
        time.sleep(0.1)
        seen = send("state")
        while True:
            event = receive()
            if event["t"] != "game":
                raise RuntimeError(f"unexpected relay acknowledgment polling after {command!r}")
            if event["n"] > seen:
                break
        state = json.loads(event["line"])
        game = state.get("game_state") or {}
        if settled(game):
            return state
    raise RuntimeError(f"original state did not settle after {command!r}")


def is_replacement_offer(before, game):
    if game.get("screen_type") != "CARD_REWARD":
        return False
    previous = {card["uuid"] for card in before["screen_state"]["cards"]}
    cards = game["screen_state"]["cards"]
    return bool(cards) and previous.isdisjoint(card["uuid"] for card in cards)


def event_deck_grid(game, event_id):
    grid = game.get("screen_state") or {}
    return (game.get("room_type") == "EventRoom" and game.get("screen_type") == "GRID" and grid.get("num_cards") == 1
            and ((event_id == "Transmorgrifier" and grid.get("for_transform") is True) or
                 (event_id == "Bonfire Elementals" and grid.get("for_purge") is True)))


def exchange_grid_cancel(conn, reader, requests, *, preview, pushed=False):
    def settled(game):
        if preview:
            return game.get("screen_type") == "GRID" and game["screen_state"].get("confirm_up") is False
        return game.get("screen_type") in ("REST", "SHOP_SCREEN")
    return exchange_until(conn, reader, requests, "cancel", settled, pushed=pushed)


def map_views(original, sim, map_screen):
    gs = original.get("game_state") or {}
    if gs.get("screen_type") != "MAP":
        return None
    if sim["screen"] != map_screen:
        return {"screen": map_screen}, {"screen": sim["screen"]}
    view = gs["screen_state"]
    node = view["current_node"]
    sy = sim["map_y"]
    actions = sorted(a["bits"] for a in sim["actions"])
    nodes = sim["info"]["map_nodes"]
    boss_action = 0 if sy == 14 else next((x for x, y, room, _ in nodes if y == sy + 1 and room == "B"), None)
    want = {"current": [node["x"], node["y"]] if view.get("first_node_chosen", node["y"] >= 0) else [None, -1],
            "destinations": ["boss"] if view["boss_available"] else sorted(n["x"] for n in view["next_nodes"])}
    got = {"current": [sim["map_x"] if sy >= 0 else None, sy],
           "destinations": ["boss"] if actions == [boss_action] else actions}
    if gs["act"] < 4:
        # The original adds a synthetic edge beyond the final map row. Boss entry is compared above.
        want["rooms"] = sorted([n["x"], n["y"], n["symbol"], sorted(c["x"] for c in n["children"] if c["y"] < 15)]
                               for n in gs["map"])
        got["rooms"] = sorted(nodes)
    return want, got


def card_offer_views(original, sim, active_offer):
    gs = original.get("game_state") or {}
    if gs.get("screen_type") != "CARD_REWARD":
        return None

    def cards(items):
        return [[c["id"], c["upgrades"]] for c in items]

    screen = gs["screen_state"]
    if gs.get("room_phase") == "COMBAT":
        expected = {"cards": cards(screen["cards"]), "skip_available": screen["skip_available"]}
        battle = sim.get("battle") or {}
        actual = {"cards": cards(battle["card_offer"]),
                  "skip_available": [2, 3, 0] in battle["valid"]} if "card_offer" in battle else None
        return expected, actual
    offers = (sim.get("info") or {}).get("cards", [])
    actual = cards(offers[active_offer]) if active_offer is not None and active_offer < len(offers) else None
    return cards(screen["cards"]), actual


def reward_tray_views(original, info, slots):
    gs = original.get("game_state") or {}
    if gs.get("screen_type") != "COMBAT_REWARD":
        return None
    expected = []
    for item in gs["screen_state"]["rewards"]:
        kind = item["reward_type"].lower()
        if kind == "stolen_gold":
            kind = "gold"  # Both claims use the same action; preserve their separate amounts and order.
        entry = [kind]
        if kind == "gold":
            entry.append(item["gold"])
        elif kind in ("relic", "potion"):
            entry.append(item[kind]["id"])
        expected.append(entry)
    fields = {"gold": "gold", "relic": "relics", "potion": "potions"}
    actual = None if slots is None else [[kind, info[fields[kind]][idx]] if kind in fields else [kind]
                                        for kind, idx in slots]
    return expected, actual


def combat_choice_views(original, sim):
    combat = (original.get("game_state") or {}).get("combat_state")
    if not combat or "end" not in original.get("available_commands", ()):
        return None
    battle = sim.get("battle") or {}
    valid = battle.get("valid", ())
    monsters = combat.get("monsters")
    targets = None if monsters is None else [i for i, m in enumerate(monsters) if not m["is_gone"] and not m.get("half_dead")]
    hand_slots = [i for i, card in enumerate(combat["hand"])
                  if card["is_playable"] and (not card.get("has_target") or targets != [])]
    expected = {"hand_slots": hand_slots, "end_turn": True}
    actual = {"hand_slots": sorted({i for kind, i, _ in valid if kind == 0}),
              "end_turn": any(kind == 4 for kind, _, _ in valid)}
    if targets is not None:
        slots = {slot: i for i, slot in enumerate(battle.get("order", ())) if slot >= 0}
        expected["card_targets"] = [[i, j] for i in expected["hand_slots"] if combat["hand"][i]["has_target"] for j in targets]
        actual["card_targets"] = sorted([i, slots.get(j, -1)] for kind, i, j in valid
                                        if kind == 0 and battle["hand"][i]["target"])
    return expected, actual


def combat_intent_views(original, sim):
    state = original.get("game_state") or {}
    combat = state.get("combat_state") or {}
    if not combat.get("monsters") or ("end" not in original.get("available_commands", ()) and
                                      state.get("screen_type") not in ("HAND_SELECT", "GRID", "CARD_REWARD")):
        return None
    hidden = any(r["id"] == "Runic Dome" for r in state.get("relics", ()))
    battle = sim.get("battle") or {}
    order, monsters = battle.get("order", ()), battle.get("monsters", ())
    expected, actual = {}, {}
    for i, monster in enumerate(combat["monsters"]):
        if monster.get("is_gone") or monster.get("half_dead"):
            continue
        intent = "NONE" if hidden else monster.get("intent")
        if intent is None or intent == "DEBUG":
            continue
        view = {"intent": intent}
        if intent.startswith("ATTACK") and monster.get("move_adjusted_damage", -1) >= 0:
            view["intent_damage"] = monster["move_adjusted_damage"]
            if monster.get("move_hits", 0) > 0:
                view["intent_hits"] = monster["move_hits"]
        expected[i] = view
        slot = order[i] if i < len(order) else -1
        actual[i] = {key: monsters[slot].get(key) for key in view} if 0 <= slot < len(monsters) else None
    return (expected, actual) if expected else None


def focus_views(original, sim):
    gs = original.get("game_state") or {}
    combat = gs.get("combat_state")
    if gs.get("class") != "DEFECT" or not combat:
        return None
    powers = {p["id"]: p["amount"] for p in combat["player"]["powers"]}
    expected = {"focus": powers.get("Focus", 0), "bias": powers.get("Bias", 0)}
    if not sim.get("battle"):
        return expected, None
    powers = dict(sim["battle"]["player"]["powers"])
    return expected, {"focus": powers.get("FOCUS", 0), "bias": powers.get("BIAS", 0)}


def heart_views(original, sim):
    gs = original.get("game_state") or {}
    combat = gs.get("combat_state") or {}
    heart = next((m for m in combat.get("monsters", ()) if m["id"] == "CorruptHeart" and not m.get("is_gone")), None)
    if heart is None:
        return None
    battle = sim.get("battle") or {}
    actual = next((m for m in battle.get("monsters", ()) if m["id"] == "CORRUPT_HEART" and not m.get("gone")), None)
    powers = {p["id"]: p["amount"] for p in heart["powers"]}
    want = {"invincible": powers.get("Invincible"), "beat_of_death": powers.get("BeatOfDeath")}
    if actual is None:
        return want, None
    powers = dict(actual["powers"])
    return want, {"invincible": powers.get("INVINCIBLE"), "beat_of_death": powers.get("BEAT_OF_DEATH")}


def stance_views(original, sim):
    state = original.get("game_state") or {}
    combat = state.get("combat_state")
    if not combat:
        return None
    stance = (combat.get("player") or {}).get("stance") or (original.get("recorder") or {}).get("stance")
    if not stance:
        return None
    battle = sim.get("battle") or {}
    stances = ("NEUTRAL", "CALM", "WRATH", "DIVINITY")
    return stance.upper(), stances[battle["stance"]] if "stance" in battle else None


def shop_views(original, sim, shop_screen):
    gs = original.get("game_state") or {}
    if gs.get("screen_type") != "SHOP_SCREEN":
        return None
    state = gs["screen_state"]
    expected = {"cards": [[c["id"], c["upgrades"], c["price"]] for c in state["cards"]],
                "purge_cost": state["purge_cost"] if state["purge_available"] else None}
    for kind in ("relics", "potions"):
        expected[kind] = [[item["id"], item["price"]] for item in state[kind]]
    if sim["screen"] != shop_screen:
        return expected, None
    info = sim["info"]
    actual = {"cards": [[c["card"]["id"], c["card"]["upgrades"], c["price"]]
                        for c in info["cards"] if c["price"] >= 0],
              "purge_cost": info["remove_cost"] if info["remove_cost"] >= 0 else None}
    for kind in ("relics", "potions"):
        actual[kind] = [[item["id"], item["price"]] for item in info[kind] if item["price"] >= 0]
    return expected, actual


def boss_reward_views(original, sim, boss_relic_screen):
    gs = original.get("game_state") or {}
    if gs.get("screen_type") != "BOSS_REWARD":
        return None
    expected = [r["id"] for r in gs["screen_state"]["relics"]]
    info = sim.get("info") or {}
    actual = info["boss_relics"] if sim["screen"] == boss_relic_screen and not info["boss_relic_taken"] else []
    return expected, actual


def rest_views(original, sim, rest_screen):
    gs = original.get("game_state") or {}
    if gs.get("screen_type") != "REST":
        return None
    names = ("rest", "smith", "recall", "lift", "toke", "dig")
    actual = [] if sim["screen"] != rest_screen else [names[a["bits"]] for a in sim["actions"] if a["bits"] < len(names)]
    return sorted(gs["screen_state"]["rest_options"]), sorted(actual)


def combat_relic_counter_views(original, sim, *, boss2_wait):
    state = original.get("game_state") or {}
    intermission = boss2_wait and state.get("act") == 3 and state.get("screen_type") == "COMPLETE"
    if not intermission and "end" not in original.get("available_commands", ()):
        return None
    combat_only = ("Letter Opener", "Velvet Choker", "StoneCalendar")
    tracked = combat_only + ("Incense Burner", "Happy Flower")
    want = {r["id"]: r["counter"] for r in state.get("relics", ()) if r["id"] in tracked}
    if not want:
        return None
    # During COMPLETE the raw battle is already the next boss. Read the previous battle's settled counters.
    actual = {r["id"]: (-1 if intermission and r["id"] in combat_only else r.get("data" if intermission else "counter"))
              for r in sim.get("relics", ()) if r["id"] in want}
    return want, {name: actual.get(name) for name in want}


def winged_boots_views(original, sim):
    relics = (original.get("game_state") or {}).get("relics", ())
    boots = next((r for r in relics if r["id"] == "WingedGreaves"), None)
    if boots is None:
        return None
    counter = next((r.get("counter") for r in sim.get("relics", ()) if r["id"] == "WingedGreaves"), None)
    return boots["counter"], counter


def key_views(original, sim):
    state = original.get("game_state") or {}
    source = state if "keys" in state else (original.get("recorder") or {})
    keys = source.get("keys")
    if not state or keys is None:
        return None
    want = {"keys": [keys[k] for k in ("ruby", "emerald", "sapphire")]}
    got = {"keys": sim["keys"]}
    if state["screen_type"] == "MAP" and not keys["emerald"]:
        node = source.get("emerald_node")
        want["burning_elite"] = [node["x"], node["y"]] if node else None
        got["burning_elite"] = sim["burning_elite"]
    return want, got


def terminal_outcome(original):
    state = original.get("game_state") or {}
    screen = state.get("screen_type")
    if screen == "COMPLETE" and state.get("act") == 4 and state.get("room_type") == "MonsterRoomBoss":
        return "victory"
    if screen == "GAME_OVER":
        victory = state["screen_state"].get("victory")
        if not isinstance(victory, bool):
            raise ValueError("original result screen has no victory flag")
        return "victory" if victory else "defeat"
    return None


def outcome_views(original, sim):
    result = terminal_outcome(original)
    return (result, {0: "defeat", 1: "active", 2: "victory"}[sim["outcome"]]) if result is not None else None


def projected_delta(original, sim, sim_state):
    from verify.lightspeed_adapter import BOSS_RELIC, MAP, REST, REWARDS, SHOP
    from verify.replay import diff
    from .oracle_adapter import BOSS_INTERMISSION

    delta = diff(sim.project(original), sim.project(sim_state))
    slots = sim._reward_list() if sim.st["screen"] == REWARDS else None
    for path, views in (("/map", map_views(original, sim.st, MAP)),
                        ("/card_offer", card_offer_views(original, sim.st, sim.card_screen)),
                        ("/reward_tray", reward_tray_views(original, sim.st["info"], slots)),
                        ("/combat_choices", combat_choice_views(original, sim.st)),
                        ("/combat_intents", combat_intent_views(original, sim.st)),
                        ("/combat_relic_counters", combat_relic_counter_views(
                            original, sim.st, boss2_wait=sim.boss2_wait or sim.st["screen"] == BOSS_INTERMISSION)),
                        ("/rest", rest_views(original, sim.st, REST)),
                        ("/shop", shop_views(original, sim.st, SHOP)),
                        ("/boss_reward", boss_reward_views(original, sim.st, BOSS_RELIC)),
                        ("/winged_boots", winged_boots_views(original, sim.st)),
                        ("/keys", key_views(original, sim.st)),
                        ("/stance", stance_views(original, sim.st)),
                        ("/focus", focus_views(original, sim.st)),
                        ("/heart_powers", heart_views(original, sim.st)),
                        ("/outcome", outcome_views(original, sim.st))):
        if views is not None:
            delta.extend(diff(*views, path=path))
    return delta


def simulator_header(header):
    if header.get("profile") != "unlocked_act4":
        raise ValueError(f"unsupported truth profile: {header.get('profile')!r}")
    # The recorder always constructs this all-unlocked profile; the adapter defaults to Act IV available.
    return {key: value for key, value in header.items() if key != "profile"}


def capture_progress(first_diff, step, delta, *, diagnostic):
    if first_diff is None and delta:
        first_diff = step
    return first_diff, first_diff is not None and not diagnostic


def compare(args, conn, trace, verify_startup=None):
    from oracle.scripted import make_policy
    from verify.replay import SimStop
    from .oracle_adapter import A20Adapter

    sim = A20Adapter(sections=("run", "combat"))
    policy = make_policy("strong_heal_str" if args.diagnostic_recorder else "strong")
    header = {"seed": args.seed, "character": args.character, "ascension": args.ascension,
              "profile": "unlocked_act4", "projection": ["run", "combat", "map", "card_offer", "reward_tray",
                                                         "combat_choices", "combat_intents", "combat_relic_counters",
                                                         "rest", "shop", "boss_reward", "winged_boots", "outcome",
                                                         "heart_powers", "focus"],
              **args.frame_header}
    if args.diagnostic_recorder:
        header.update(mode="diagnostic", game_tips="reset_33", playtime="frozen_0")
    if args.communication_mod_sha256:
        header.update(communication_mod_sha256=args.communication_mod_sha256,
                      communication_mod_version=COMMUNICATION_MOD_VERSION, observation_extension=OBSERVATION_EXTENSION)
    if args.diagnostic_recorder or args.communication_mod_sha256:
        header["projection"].extend(("keys", "stance"))
    command = f"start {args.character} {args.ascension} {args.seed}"
    requests = itertools.count(1)
    prior = {}
    queued_offers = 0
    pushed = bool(args.communication_mod_sha256)  # Live overrides require Apollo .5.
    event_id = None
    first_diff = None

    def refresh():
        time.sleep(0.1)
        return exchange(conn, reader, next(requests), "state")

    try:
        with conn.makefile("rb") as reader:
            hello = json.loads(reader.readline())
            if hello.get("t") != "hello" or hello.get("token") != args.token:
                raise RuntimeError("unexpected relay handshake")
            menu = json.loads(reader.readline())
            if menu.get("t") != "game" or "start" not in json.loads(menu["line"])["available_commands"]:
                raise RuntimeError("original did not reach its start menu")
            if verify_startup:
                verify_startup()
            sim.reset(simulator_header(header))
            print(json.dumps({"type": "header", **header}), file=trace, flush=True)
            conn.settimeout(args.reply_timeout)
            for step in range(1, args.steps + 1):
                started = time.perf_counter_ns()
                prior_game = prior.get("game_state") or {}
                prior_screen = prior_game.get("screen_state") or {}
                room = prior_game.get("room_type")
                if prior_game.get("screen_type") != "GRID":
                    event_id = prior_screen.get("event_id")
                known_grid = ((event_deck_grid(prior_game, event_id) and prior_screen.get("confirm_up")) or
                              (room == "NeowRoom" and (prior_screen.get("for_transform") or prior_screen.get("for_upgrade")) and prior_screen.get("confirm_up")) or
                              (room == "RestRoom" and prior_screen.get("for_upgrade")) or
                              (room == "ShopRoom" and prior_screen.get("for_purge")))
                parts = command.split()
                slot = int(parts[2]) if len(parts) in (3, 4) and parts[0] == "potion" and parts[2].isdecimal() else -1
                selection_potion = (prior_game.get("combat_state") and prior_game.get("screen_type") in ("GRID", "HAND_SELECT", "CARD_REWARD")
                                    and 0 <= slot < len(prior_game["potions"]) and parts[1] in ("discard", "use"))
                boss_fruit = (prior_game.get("screen_type") == "COMPLETE" and prior_game.get("act") == 3 and
                              room == "MonsterRoomBoss" and 0 <= slot < len(prior_game["potions"]) and
                              parts[1] == "use" and prior_game["potions"][slot]["id"] == "Fruit Juice")
                if queued_offers and prior_game.get("screen_type") == "CARD_REWARD" and parts[0] in ("choose", "skip"):
                    original = exchange_until(conn, reader, requests, command,
                                              lambda game: is_replacement_offer(prior_game, game), polls=60, pushed=pushed)
                    queued_offers -= 1
                elif selection_potion or boss_fruit:
                    original = exchange_until(conn, reader, requests, command,
                                              lambda game: game["potions"][slot]["id"] == "Potion Slot", pushed=pushed and selection_potion)
                    if prior_game.get("screen_type") == "CARD_REWARD" and parts[1] == "use" and prior_game["potions"][slot]["id"] in (
                            "AttackPotion", "SkillPotion", "PowerPotion", "ColorlessPotion"):
                        queued_offers += 1
                elif command == "cancel" and prior_game.get("screen_type") == "GRID" and known_grid:
                    original = exchange_grid_cancel(conn, reader, requests, preview=prior_screen["confirm_up"], pushed=pushed)
                else:
                    original = exchange(conn, reader, next(requests), command)
                stable = await_ready(settle_card_reward(prior, command, original, refresh), refresh)
                if args.communication_mod_sha256:
                    validate_observation_extension(stable, required=OBSERVATION_EXTENSION)
                if args.diagnostic_recorder and "recorder" not in stable:
                    raise RuntimeError("diagnostic recorder did not attach its state")
                original_ns = time.perf_counter_ns() - started
                sim_ns = None
                delta = None
                if first_diff is None:
                    try:
                        started = time.perf_counter_ns()
                        sim_state = sim.step(command, prior=prior)
                        sim_ns = time.perf_counter_ns() - started
                        delta = projected_delta(stable, sim, sim_state)
                    except SimStop as exc:
                        delta = [["adapter", str(exc)]]
                gs = stable.get("game_state") or {}
                print(json.dumps({"step": step, "command": command, "original": stable, "diff": delta,
                                  "original_ns": original_ns, "sim_ns": sim_ns}),
                      file=trace, flush=True)
                print(step, command, gs.get("screen_type"), gs.get("floor"),
                      "recorded only" if delta is None else delta[0] if delta else
                      ("ok (settled)" if stable is not original else "ok"), flush=True)
                first_diff, stop = capture_progress(first_diff, step, delta,
                                                    diagnostic=args.diagnostic_recorder is not None)
                if stop:
                    return 1
                if gs.get("screen_type") == "COMPLETE" and terminal_outcome(stable):
                    break
                command = next_scripted_command(prior, command, stable, policy(stable))
                prior = stable
                if not command:
                    break
            if first_diff is not None:
                print(f"Recorded {step} original decisions; first difference at {first_diff}.")
                return 1
            print(f"Matched {step} decisions under {', '.join(header['projection'])} projection.")
            return 0
    finally:
        sim.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("game", "workshop", "communication-mod", "java", "toolkit", "replay", "out"):
        parser.add_argument(f"--{name}", type=lambda s: Path(s).resolve(), required=True)
    parser.add_argument("--character", choices=("IRONCLAD", "THE_SILENT", "DEFECT", "WATCHER"), default="THE_SILENT")
    parser.add_argument("--ascension", type=int, choices=range(21), default=20)
    parser.add_argument("--seed", default="11111")
    parser.add_argument("--steps", type=int, default=50)
    parser.add_argument("--reply-timeout", type=int, default=20, help="seconds per game command reply")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--diagnostic-recorder", type=Path,
                       help="optional local recorder mod with test-only commands; never a benchmark")
    modes.add_argument("--fixed-frame-mod", type=Path, help="standalone 60 Hz logical-clock mod")
    parser.add_argument("--fixed-frame-sha256", help="expected SHA-256 of --fixed-frame-mod")
    parser.add_argument("--communication-mod-sha256", help="pinned SHA-256 of rebuilt Apollo CommunicationMod")
    args = parser.parse_args()
    if args.communication_mod_sha256 is not None and (
            not (args.fixed_frame_mod or args.diagnostic_recorder) or not re.fullmatch(r"[0-9a-f]{64}", args.communication_mod_sha256)):
        parser.error("--communication-mod-sha256 requires a lowercase SHA-256 and --fixed-frame-mod or --diagnostic-recorder")
    if args.steps < 1:
        parser.error("--steps must be positive")
    if args.reply_timeout < 1:
        parser.error("--reply-timeout must be positive")
    if (args.fixed_frame_mod is None) != (args.fixed_frame_sha256 is None):
        parser.error("--fixed-frame-mod and --fixed-frame-sha256 are required together")
    args.frame_header = {"frame_timing": "recorder" if args.diagnostic_recorder else "native"}
    if args.fixed_frame_mod:
        try:
            args.frame_header = fixed_frame_header(args.fixed_frame_mod, args.fixed_frame_sha256)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
            parser.error(str(exc))
    relay = args.toolkit / "oracle/relay.py"
    if any(ch.isspace() for ch in str(relay) + sys.executable):
        parser.error("toolkit and Python paths may not contain whitespace")
    os.environ["STS_REPLAY_EXE"] = str(args.replay)
    sys.path.insert(0, str(args.toolkit))
    with tempfile.TemporaryDirectory(prefix="sts-apollo-oracle-", dir="/tmp") as tmp:
        game = prepare_game(args, Path(tmp))
        verify_startup = None
        if args.fixed_frame_mod:
            dest = game / "mods" / f"{FIXED_FRAME_MOD_ID}.jar"
            shutil.copyfile(args.fixed_frame_mod, dest)
            fixed_frame_header(dest, args.fixed_frame_sha256)
            expected_mods = {}
            for jar in (game / "mods").glob("*.jar"):
                manifest = mod_manifest(jar)
                expected_mods[manifest["modid"]] = manifest["version"]

            def verify_startup():
                text = args.out.with_suffix(".log").read_text(encoding="utf-8", errors="replace")
                verify_fixed_frame_startup(text, expected_mods)
                print("Verified original's fixed 60 Hz clock and loaded mods.", flush=True)

        home = Path(tmp) / "home"
        config = home / ".config/ModTheSpire"
        (config / "BaseMod").mkdir(parents=True)
        (config / "BaseMod/basemod-config.properties").write_text("basemod-fixes=false\nconsole-enabled=false\n")
        (config / "CommunicationMod").mkdir()
        with socket.socket() as server, args.out.open("x") as trace, args.out.with_suffix(".log").open("x") as log:
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            server.settimeout(40)
            args.token = secrets.token_hex(16)
            (config / "CommunicationMod/config.properties").write_text(
                f"command={sys.executable} -I -u {relay} --port {server.getsockname()[1]} --token {args.token}\n"
                "runAtGameStart=true\nmaxInitializationTimeout=10\nverbose=false\n")
            blocked_env = {"_JAVA_OPTIONS", "JDK_JAVA_OPTIONS", "CLASSPATH"}
            env = {k: v for k, v in os.environ.items() if k not in blocked_env}
            env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"),
                       XDG_DATA_HOME=str(home / ".local/share"),
                       JAVA_TOOL_OPTIONS=f"-Duser.home={home} -Djava.io.tmpdir={game / 'tmp'}")
            mods = "basemod,CommunicationMod"
            if args.fixed_frame_mod:
                mods += f",{FIXED_FRAME_MOD_ID}"
            if args.diagnostic_recorder:
                shutil.copyfile(args.diagnostic_recorder, game / "mods/stsrecorder.jar")
                env.update(STS_RECORDER_SITES=str(args.toolkit / "oracle/recorder/unseeded_sites.txt"),
                           STS_RECORDER_PLAYTIME="0")
                mods += ",stsrecorder"
            argv = [str(args.java), "-Xmx1G", "-jar", "ModTheSpire.jar", "--skip-launcher", "--skip-intro", "--mods", mods]
            p = subprocess.Popen(argv, cwd=game, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            try:
                conn, _ = server.accept()
                with conn:
                    conn.settimeout(90)
                    return compare(args, conn, trace, verify_startup)
            finally:
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(8)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()


if __name__ == "__main__":
    sys.exit(main())
