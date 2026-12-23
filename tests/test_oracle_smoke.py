import gzip
import io
from pathlib import Path
import unittest

from tools import oracle_replay, oracle_smoke
from tools.oracle_replay import combat_card_rng_views, full_run_timing, read_recording, require_nosl_commands
from tools.oracle_smoke import simulator_header

from tools.oracle_smoke import (
    card_offer_views, combat_choice_views, combat_intent_views, key_views, map_views, next_scripted_command, outcome_views,
    boss_reward_views, capture_progress, focus_views, heart_views, reward_tray_views, rest_views, settle_card_reward, shop_views,
    stance_views, terminal_outcome,
)


def state(screen, count, cards=()):
    return {"in_game": True, "game_state": {
        "screen_type": screen, "deck": ["existing"] * count,
        "screen_state": {"cards": list(cards)},
    }}


class EventGridTest(unittest.TestCase):
    def test_only_two_identified_single_card_events(self):
        grid = {"room_type": "EventRoom", "screen_type": "GRID", "screen_state": {"for_transform": True, "num_cards": 1}}
        self.assertTrue(oracle_smoke.event_deck_grid(grid, "Transmorgrifier"))
        self.assertFalse(oracle_smoke.event_deck_grid(grid, "Bonfire Elementals"))
        self.assertFalse(oracle_smoke.event_deck_grid(grid, "Living Wall"))
        grid["screen_state"] = {"for_purge": True, "num_cards": 1}
        self.assertTrue(oracle_smoke.event_deck_grid(grid, "Bonfire Elementals"))
        grid["screen_state"]["num_cards"] = 2
        self.assertFalse(oracle_smoke.event_deck_grid(grid, "Bonfire Elementals"))


class ChainedDiscoveryTest(unittest.TestCase):
    def test_new_offer_even_when_names_repeat(self):
        first = {"screen_type": "CARD_REWARD", "screen_state": {"cards": [{"id": "Strike", "uuid": "a"}]}}
        second = {"screen_type": "CARD_REWARD", "screen_state": {"cards": [{"id": "Strike", "uuid": "b"}]}}
        self.assertFalse(oracle_smoke.is_replacement_offer(first, first))
        self.assertFalse(oracle_smoke.is_replacement_offer(first, {"screen_type": "NONE"}))
        self.assertTrue(oracle_smoke.is_replacement_offer(first, second))


class CardRewardSettlementTest(unittest.TestCase):
    @unittest.skipUnless((Path(__file__).parent / 'fixtures').is_dir(), 'requires local replay archive')
    def test_sapphire_reward_waits_for_key_not_just_the_linked_relic_removal(self):
        trace = Path(__file__).parent / "fixtures/a20-fixed-frame/defect-42103-first-diff.jsonl.gz"
        with gzip.open(trace, "rt") as stream:
            _, rows = read_recording(stream, 128)
        before, early = (row["original"] for row in rows[-2:])
        command = rows[-1]["command"]
        self.assertFalse(early["game_state"]["keys"]["sapphire"])
        self.assertEqual(early["game_state"]["choice_list"], ["gold"])
        # The first run stopped here. Only the subsequent poll is synthetic.
        game = early["game_state"]
        settled = dict(early, game_state=dict(game, keys=dict(game["keys"], sapphire=True)))
        refreshes = iter([early, settled])
        self.assertIs(settle_card_reward(before, command, early, lambda: next(refreshes)), settled)
        self.assertIs(settle_card_reward(before, command, settled, self.fail), settled)
        self.assertIs(settle_card_reward(before, "choose 1", early, self.fail), early)
        with self.assertRaisesRegex(RuntimeError, "sapphire"):
            settle_card_reward(before, command, early, lambda: early)

    def test_emerald_reward_only_waits_when_the_key_flag_is_observable(self):
        before = state("COMBAT_REWARD", 12)
        before["game_state"]["choice_list"] = ["emerald_key"]
        early = state("COMBAT_REWARD", 12)
        self.assertIs(settle_card_reward(before, "choose 0", early, self.fail), early)
        for reply in (before, early):
            reply["game_state"]["keys"] = {"emerald": False, "sapphire": True}
        settled = state("COMBAT_REWARD", 12)
        settled["game_state"]["keys"] = {"emerald": True, "sapphire": True}
        self.assertIs(settle_card_reward(before, "choose 0", early, lambda: settled), settled)

    def test_match_waits_only_for_a_removed_pair(self):
        def board(count, deck=13):
            reply = state('EVENT', deck)
            reply['game_state']['screen_state'].update(event_id='Match and Keep!', options=[{}] * count,
                    match_face_up=[dict(position=2, id='Clumsy')] if count == 11 else [])
            return reply
        first, early, settled = board(11), board(10), board(10, 14)
        self.assertIs(settle_card_reward(first, 'choose 0', early, lambda: settled), settled)
        self.assertIs(settle_card_reward(board(12), 'choose 2', first, self.fail), first)
        mismatch = board(12)
        self.assertIs(settle_card_reward(first, 'choose 1', mismatch, self.fail), mismatch)
        first['game_state']['relics'] = [dict(id='Omamori', counter=1)]
        early['game_state']['relics'] = [dict(id='Omamori', counter=0)]
        self.assertIs(settle_card_reward(first, 'choose 0', early, self.fail), early)

    def test_choose_waits_for_delayed_deck_insertion(self):
        before = state("CARD_REWARD", 12, ["Outmaneuver", "All-Out Attack", "Piercing Wail"])
        early = state("COMBAT_REWARD", 12)
        settled = state("COMBAT_REWARD", 13)
        refreshes = iter([early, settled])
        self.assertIs(settle_card_reward(before, "choose 1", early, lambda: next(refreshes)), settled)

    def test_neow_card_claim_settles_after_returning_to_event(self):
        before = state("CARD_REWARD", 11, ["Worship", "CutThroughFate", "WheelKick"])
        before["game_state"]["room_type"] = "NeowRoom"
        early = state("EVENT", 11)
        settled = state("EVENT", 12)
        self.assertIs(settle_card_reward(before, "choose 2", early, lambda: settled), settled)

    def test_neow_direct_rare_card_waits_for_deck_insertion(self):
        before = state("EVENT", 11)
        before["game_state"].update(room_type="NeowRoom", choice_list=["obtain a random rare card"])
        early = state("EVENT", 11)
        settled = state("EVENT", 12)
        self.assertIs(settle_card_reward(before, "choose 0", early, lambda: settled), settled)

    def test_neow_transformation_waits_for_replacement_after_removal(self):
        before = state("GRID", 11)
        before["game_state"]["room_type"] = "NeowRoom"
        before["game_state"]["screen_state"]["for_transform"] = True
        early = state("EVENT", 10)
        settled = state("EVENT", 11)
        self.assertIs(settle_card_reward(before, "confirm", early, lambda: settled), settled)

    def test_transmogrifier_waits_for_the_replacement_after_confirm(self):
        before = state("GRID", 16)
        before["game_state"].update(room_type="EventRoom")
        before["game_state"]["screen_state"].update(for_transform=True, confirm_up=True)
        early, settled = state("EVENT", 15), state("EVENT", 16)
        for frame in (early, settled):
            frame["game_state"]["screen_state"]["event_id"] = "Transmorgrifier"
        self.assertIs(settle_card_reward(before, "confirm", early, lambda: settled), settled)

        before["game_state"]["relics"] = [{"id": "Omamori", "counter": 2}]
        early["game_state"]["relics"] = [{"id": "Omamori", "counter": 1}]
        self.assertIs(settle_card_reward(before, "confirm", early, lambda: self.fail("curse was blocked")), early)

        before["game_state"]["screen_state"]["for_transform"] = False
        self.assertIs(settle_card_reward(before, "confirm", early, lambda: self.fail("not a transform")), early)

    def test_golden_idol_outrun_waits_for_injury_unless_omamori_blocks_it(self):
        before = state("EVENT", 16)
        gs = before["game_state"]
        gs["screen_state"].update(event_id="Golden Idol", options=[{}, {}, {}])
        gs["relics"] = []
        early, settled = state("EVENT", 16), state("EVENT", 17)
        self.assertIs(settle_card_reward(before, "choose 0", early, lambda: settled), settled)
        gs["relics"] = [{"id": "Omamori", "counter": 1}]
        self.assertIs(settle_card_reward(before, "choose 0", early, lambda: self.fail("curse was blocked")), early)

    def test_liars_game_waits_only_on_continue_for_doubt_unless_blocked(self):
        before = state("EVENT", 16)
        early, settled = state("EVENT", 16), state("EVENT", 17)
        before["game_state"].update(choice_list=["continue"], relics=[])
        for frame in (before, early, settled):
            frame["game_state"]["screen_state"]["event_id"] = "Liars Game"
        early["game_state"]["choice_list"] = settled["game_state"]["choice_list"] = ["leave"]
        settled["game_state"]["deck"][-1] = {"id": "Doubt"}
        self.assertIs(settle_card_reward(before, "choose 0", early, lambda: settled), settled)
        with self.assertRaisesRegex(RuntimeError, "reward card did not reach the deck"):
            settle_card_reward(before, "choose 0", early, lambda: early)
        before["game_state"]["relics"] = [{"id": "Omamori", "counter": 1}]
        self.assertIs(settle_card_reward(before, "choose 0", early, lambda: self.fail("curse was blocked")), early)
        before["game_state"].update(choice_list=["agree", "disagree"], relics=[])
        self.assertIs(settle_card_reward(before, "choose 0", early, lambda: self.fail("not yet Continue")), early)

    def test_skip_does_not_wait_for_a_new_card(self):
        before = state("CARD_REWARD", 12, ["All-Out Attack"])
        after = state("COMBAT_REWARD", 12)

        def refresh():
            self.fail("skip must not request another snapshot")

        self.assertIs(settle_card_reward(before, "skip", after, refresh), after)

    def test_unsettled_claim_is_a_capture_error(self):
        before = state("CARD_REWARD", 12, ["All-Out Attack"])
        early = state("COMBAT_REWARD", 12)
        with self.assertRaisesRegex(RuntimeError, "reward card did not reach the deck"):
            settle_card_reward(before, "choose 0", early, lambda: early)


class NeowCancelTransportTest(unittest.TestCase):
    def test_capture_waits_for_command_readiness_without_repeating_action(self):
        early = {'ready_for_command': False, 'game_state': {'screen_type': 'GRID'}}
        ready = dict(early, ready_for_command=True)
        self.assertIs(oracle_smoke.await_ready(early, lambda: ready), ready)
        self.assertIs(oracle_smoke.await_ready(ready, lambda: self.fail('already settled')), ready)
        with self.assertRaisesRegex(RuntimeError, 'ready_for_command'):
            oracle_smoke.await_ready(early, lambda: early)

    def test_ready_combat_waits_for_visible_intents(self):
        def combat(intent, **flags):
            return dict(ready_for_command=True, game_state=dict(screen_type='NONE', observation_extension=4,
                        combat_state=dict(monsters=[dict(intent=intent, **flags)])))
        early, ready = combat('DEBUG'), combat('ATTACK')
        self.assertIs(oracle_smoke.await_ready(early, lambda: ready), ready)
        with self.assertRaisesRegex(RuntimeError, 'monster intent'):
            oracle_smoke.await_ready(early, lambda: early)
        hidden = combat('DEBUG')
        hidden['game_state']['relics'] = [{'id': 'Runic Dome'}]
        for settled in (hidden, combat('NONE'), combat('DEBUG', is_gone=True), combat('DEBUG', half_dead=True)):
            self.assertIs(oracle_smoke.await_ready(settled, lambda: self.fail('not visible')), settled)

    def test_ready_hand_click_waits_for_the_selected_card_to_stop_moving(self):
        def hand(x, y):
            return dict(ready_for_command=True, game_state=dict(screen_type='HAND_SELECT', observation_extension=4,
                        screen_state=dict(selected=[dict(uuid='defend')], selected_clicks=[[x, y]])))
        early, target = hand(561, 946), hand(960, 380)
        updates = iter([hand(748, 681), hand(960, 380), target])
        self.assertIs(oracle_smoke.await_ready(early, lambda: next(updates)), target)
        moving = iter(hand(960, i) for i in range(380, 480))
        with self.assertRaisesRegex(RuntimeError, 'selected card'):
            oracle_smoke.await_ready(early, lambda: next(moving))

    def test_selection_potion_is_sent_once_even_if_screen_does_not_change(self):
        from unittest.mock import Mock, patch
        frames = [{"t": "sent", "seq": 1, "n_before": 4}, {"t": "sent", "seq": 2, "n_before": 4},
                  {"t": "game", "n": 5, "line": '{"game_state":{"potions":[{"id":"LiquidBronze"}]}}'},
                  {"t": "sent", "seq": 3, "n_before": 5},
                  {"t": "game", "n": 6, "line": '{"game_state":{"potions":[{"id":"Potion Slot"}]}}'}]
        reader = io.StringIO("".join(oracle_smoke.json.dumps(frame) + "\n" for frame in frames))
        conn = Mock()
        with patch.object(oracle_smoke.time, "sleep"):
            oracle_smoke.exchange_until(conn, reader, iter(range(1, 4)), "potion discard 0",
                                        lambda game: game["potions"][0]["id"] == "Potion Slot")
        self.assertEqual([oracle_smoke.json.loads(call.args[0])["cmd"] for call in conn.sendall.call_args_list],
                         ["potion discard 0", "state", "state"])

    def test_pushed_cancel_does_not_pollute_the_next_choice(self):
        from unittest.mock import Mock
        frames = [{"t": "sent", "seq": 1, "n_before": 4},
                  {"t": "game", "n": 5, "line": '{"ready_for_command":true,"game_state":{"screen_type":"GRID","screen_state":{"confirm_up":false}}}'},
                  {"t": "sent", "seq": 2, "n_before": 5},
                  {"t": "game", "n": 6, "line": '{"ready_for_command":true,"game_state":{"screen_type":"GRID","screen_state":{"confirm_up":true}}}'}]
        reader = io.StringIO("".join(oracle_smoke.json.dumps(frame) + "\n" for frame in frames))
        conn = Mock()
        requests = iter(range(1, 4))
        grid = oracle_smoke.exchange_grid_cancel(conn, reader, requests, preview=True, pushed=True)
        self.assertFalse(grid['game_state']['screen_state']['confirm_up'])
        preview = oracle_smoke.exchange(conn, reader, next(requests), 'choose 1')
        self.assertTrue(preview['game_state']['screen_state']['confirm_up'])
        self.assertEqual([oracle_smoke.json.loads(call.args[0])['cmd'] for call in conn.sendall.call_args_list],
                         ['cancel', 'choose 1'])

    def test_grid_cancel_sent_once_and_stale_preview_polled_read_only(self):
        class Connection:
            def __init__(self):
                self.commands = []

            def sendall(self, payload):
                self.commands.append(oracle_smoke.json.loads(payload)["cmd"])

        frames = [{"t": "sent", "seq": 1, "n_before": 4}, {"t": "sent", "seq": 2, "n_before": 4},
                  {"t": "game", "n": 5, "line": '{"game_state":{"screen_type":"GRID","screen_state":{"confirm_up":true}}}'},
                  {"t": "sent", "seq": 3, "n_before": 5},
                  {"t": "game", "n": 6, "line": '{"game_state":{"screen_type":"GRID","screen_state":{"confirm_up":false}}}'}]
        reader = io.StringIO("".join(oracle_smoke.json.dumps(frame) + "\n" for frame in frames))
        conn = Connection()
        result = oracle_smoke.exchange_grid_cancel(conn, reader, iter(range(1, 6)), preview=True)
        self.assertFalse(result["game_state"]["screen_state"]["confirm_up"])
        self.assertEqual(conn.commands, ["cancel", "state", "state"])


class RewardSmokePolicyTest(unittest.TestCase):
    def test_leaving_shop_closes_room_instead_of_reopening_shop(self):
        after = {"game_state": {"screen_type": "SHOP_ROOM"}, "available_commands": ["choose", "proceed"]}
        self.assertEqual(next_scripted_command({}, "leave", after, "choose 0"), "proceed")
    def test_skipping_the_only_remaining_card_reward_moves_to_map(self):
        before = state("CARD_REWARD", 14, ["unwanted card"])
        after = state("COMBAT_REWARD", 14)
        after["available_commands"] = ["choose", "proceed"]
        after["game_state"]["screen_state"]["rewards"] = [{"reward_type": "CARD"}]
        self.assertEqual(next_scripted_command(before, "skip", after, "choose 0"), "proceed")

    def test_remaining_non_card_reward_is_not_skipped(self):
        before = state("CARD_REWARD", 14, ["unwanted card"])
        after = state("COMBAT_REWARD", 14)
        after["available_commands"] = ["choose", "proceed"]
        after["game_state"]["screen_state"]["rewards"] = [{"reward_type": "GOLD"}, {"reward_type": "CARD"}]
        self.assertEqual(next_scripted_command(before, "skip", after, "choose 0"), "choose 0")


class CombatCardRngTest(unittest.TestCase):
    def test_same_counter_does_not_hide_a_different_rng_word(self):
        want = {"counter": 3, "s0": "-3468362730334926304", "s1": "3227983231407178163"}
        got = dict(want, s1="1")
        original = {"game_state": {"combat_state": {"turn": 1}},
                    "recorder": {"rng": {"cardRandomRng": want}}}
        sim = {"battle": {"rng": {"cardRandomRng": got}}}
        self.assertEqual(combat_card_rng_views(original, sim), (want, got))
        self.assertNotEqual(*combat_card_rng_views(original, sim))

    def test_missing_combat_state_words_are_a_capture_error_not_a_match(self):
        original = {"game_state": {"combat_state": {"turn": 1}}}
        with self.assertRaisesRegex(ValueError, "original"):
            combat_card_rng_views(original, {})
        original["recorder"] = {"rng": {"cardRandomRng": {"counter": 3, "s0": "-1", "s1": "2"}}}
        with self.assertRaisesRegex(ValueError, "C\\+\\+"):
            combat_card_rng_views(original, {})
        self.assertIsNone(combat_card_rng_views({"game_state": {"screen_type": "MAP"}}, {}))


class RunRngTest(unittest.TestCase):
    def test_run_rng_compares_both_words_and_rejects_missing_samples(self):
        want = {"counter": 7, "s0": "-101", "s1": "102"}
        got = {**want, "s0": "0"}
        original = {"game_state": {"act": 2, "floor": 23}, "recorder": {"rng": {"merchantRng": want}}}
        cpp = {"act": 2, "floor": 23, "in_battle": False, "rng": {"merchantRng": got}}
        self.assertEqual(oracle_replay.run_rng_views(original, cpp, "merchantRng"), (want, got))
        with self.assertRaisesRegex(ValueError, "original.*eventRng"):
            oracle_replay.run_rng_views(original, cpp, "eventRng")

    def test_calling_bell_preview_compares_pre_commit_words_and_confirm_compares_new_words(self):
        before = {"counter": 359, "s0": "-3", "s1": "17"}
        after = {"counter": 368, "s0": "4", "s1": "-9"}
        old = {"act": 2, "floor": 34, "in_battle": False, "rng": {"cardRng": before}}
        cpp = {**old, "rng": {"cardRng": after}}
        original = {"game_state": {"act": 2, "floor": 34, "screen_type": "GRID", "screen_state": {
            "confirm_up": True, "cards": [{"id": "CurseOfTheBell"}]}}, "recorder": {"rng": {"cardRng": before}}}
        self.assertTrue(oracle_replay.calling_bell_preview(original))
        self.assertEqual(oracle_replay.run_rng_views(original, cpp, "cardRng"), (before, after))
        self.assertEqual(oracle_replay.run_rng_views(original, old, "cardRng"), (before, before))
        original["game_state"]["screen_type"] = "COMBAT_REWARD"
        original["recorder"]["rng"]["cardRng"] = after
        self.assertFalse(oracle_replay.calling_bell_preview(original))
        self.assertEqual(oracle_replay.run_rng_views(original, cpp, "cardRng"), (after, after))

    def test_neow_rng_can_be_absent_only_before_the_original_offers_rewards(self):
        run = {"act": 1, "floor": 0, "in_battle": False}
        game = {"act": 1, "floor": 0, "room_type": "NeowRoom", "choice_list": ["talk"]}
        frame = {"game_state": game, "recorder": {"rng": {}}}
        self.assertIsNone(oracle_replay.run_rng_views(frame, run, "NeowEvent.rng"))
        with self.assertRaisesRegex(ValueError, "original.*potionRng"):
            oracle_replay.run_rng_views(frame, run, "potionRng")
        game["choice_list"] = ["upgrade a card"]
        with self.assertRaisesRegex(ValueError, "original.*NeowEvent"):
            oracle_replay.run_rng_views(frame, run, "NeowEvent.rng")

    def test_run_rng_skips_battles_and_pre_advanced_floors(self):
        original = {"game_state": {"act": 3, "floor": 50}}
        cpp = {"act": 3, "floor": 51, "in_battle": True}
        self.assertIsNone(oracle_replay.run_rng_views(original, cpp, "cardRng"))
        self.assertIsNone(oracle_replay.run_rng_views(original, {**cpp, "in_battle": False}, "cardRng"))
        original["game_state"]["combat_state"] = {"turn": 1}
        self.assertIsNone(oracle_replay.run_rng_views(original, {**cpp, "floor": 50, "in_battle": False}, "cardRng"))


class DiagnosticCaptureTest(unittest.TestCase):
    def test_diagnostic_capture_preserves_first_difference_without_stopping(self):
        self.assertEqual(capture_progress(None, 647, [["/map"]], diagnostic=True), (647, False))
        self.assertEqual(capture_progress(647, 648, None, diagnostic=True), (647, False))

    def test_ordinary_capture_stops_on_first_difference(self):
        self.assertEqual(capture_progress(None, 647, [["/map"]], diagnostic=False), (647, True))


class CombatIntentProjectionTest(unittest.TestCase):
    def test_compares_visible_attack_damage_in_presented_monster_order(self):
        original = {"available_commands": ["end"], "game_state": {"combat_state": {"monsters": [
            {"intent": "ATTACK", "move_adjusted_damage": 6, "move_hits": 2},
            {"intent": "DEBUG"}, {"intent": "BUFF", "is_gone": True},
        ]}}}
        sim = {"battle": {"order": [1, 0, -1], "monsters": [{"intent": "DEFEND"},
                          {"intent": "ATTACK", "intent_damage": 5, "intent_hits": 2}]}}
        self.assertEqual(combat_intent_views(original, sim),
                         ({0: {"intent": "ATTACK", "intent_damage": 6, "intent_hits": 2}},
                          {0: {"intent": "ATTACK", "intent_damage": 5, "intent_hits": 2}}))

    def test_runic_dome_does_not_use_hidden_reference_damage(self):
        original = {"available_commands": ["end"], "game_state": {"relics": [{"id": "Runic Dome"}],
                    "combat_state": {"monsters": [{"intent": "ATTACK", "move_adjusted_damage": 6, "move_hits": 2}]}}}
        sim = {"battle": {"order": [0], "monsters": [{"intent": "NONE"}]}}
        self.assertEqual(combat_intent_views(original, sim), ({0: {"intent": "NONE"}}, {0: {"intent": "NONE"}}))
        original["available_commands"] = ["choose"]
        self.assertIsNone(combat_intent_views(original, sim))
        original["game_state"]["screen_type"] = "HAND_SELECT"
        self.assertEqual(combat_intent_views(original, sim), ({0: {"intent": "NONE"}}, {0: {"intent": "NONE"}}))


class FocusProjectionTest(unittest.TestCase):
    def test_focus_and_its_decay_are_compared_even_when_no_orbs_are_evoked(self):
        original = {"game_state": {"class": "DEFECT", "combat_state": {"player": {"powers": [
            {"id": "Focus", "amount": 4}, {"id": "Bias", "amount": 1},
        ]}}}}
        sim = {"battle": {"player": {"powers": [["FOCUS", 3], ["BIAS", 1]]}}}
        self.assertEqual(focus_views(original, sim), ({"focus": 4, "bias": 1}, {"focus": 3, "bias": 1}))


class HeartProjectionTest(unittest.TestCase):
    def test_compares_remaining_invincible_and_current_beat_of_death(self):
        original = {"game_state": {"combat_state": {"monsters": [{"id": "CorruptHeart", "powers": [
            {"id": "BeatOfDeath", "amount": 3}, {"id": "Invincible", "amount": 173},
        ]}]}}}
        sim = {"battle": {"monsters": [{"id": "CORRUPT_HEART", "powers": [["INVINCIBLE", 200], ["BEAT_OF_DEATH", 2]]}]}}
        self.assertEqual(heart_views(original, sim), ({"invincible": 173, "beat_of_death": 3},
                                                     {"invincible": 200, "beat_of_death": 2}))


class StanceProjectionTest(unittest.TestCase):
    def test_compares_calm_and_wrath_as_distinct_visible_states(self):
        original = {"game_state": {"combat_state": {"turn": 2}}, "recorder": {"stance": "Wrath"}}
        self.assertEqual(stance_views(original, {"battle": {"stance": 1}}), ("WRATH", "CALM"))

    def test_missing_original_stance_is_not_a_match(self):
        original = {"game_state": {"combat_state": {"turn": 2}}}
        self.assertIsNone(stance_views(original, {"battle": {"stance": 0}}))


class ShopProjectionTest(unittest.TestCase):
    def test_compares_price_and_upgrade_for_an_unbought_card(self):
        original = {"game_state": {"screen_type": "SHOP_SCREEN", "screen_state": {
            "cards": [{"id": "Feed", "upgrades": 1, "price": 157}], "relics": [], "potions": [],
            "purge_available": True, "purge_cost": 75,
        }}}
        sim = {"screen": 8, "info": {
            "cards": [{"card": {"id": "Feed", "upgrades": 0}, "price": 156}],
            "relics": [], "potions": [], "remove_cost": 75,
        }}
        want, got = shop_views(original, sim, 8)
        self.assertEqual(want["cards"], [["Feed", 1, 157]])
        self.assertEqual(got["cards"], [["Feed", 0, 156]])

    def test_unavailable_purge_and_sold_slots_are_not_visible_offers(self):
        original = {"game_state": {"screen_type": "SHOP_SCREEN", "screen_state": {
            "cards": [], "relics": [], "potions": [], "purge_available": False, "purge_cost": 100,
        }}}
        sim = {"screen": 8, "info": {"cards": [{"price": -1}], "relics": [], "potions": [], "remove_cost": -1}}
        want, got = shop_views(original, sim, 8)
        self.assertEqual(want, {"cards": [], "relics": [], "potions": [], "purge_cost": None})
        self.assertEqual(want, got)


class BossRewardProjectionTest(unittest.TestCase):
    def test_checks_unselected_boss_relics_in_display_order(self):
        original = {"game_state": {"screen_type": "BOSS_REWARD", "screen_state": {"relics": [
            {"id": "Calling Bell"}, {"id": "Astrolabe"}, {"id": "Runic Dome"},
        ]}}}
        sim = {"screen": 3, "info": {"boss_relics": ["Calling Bell", "Runic Dome", "Astrolabe"],
                                     "boss_relic_taken": False}}
        self.assertEqual(boss_reward_views(original, sim, 3),
                         (["Calling Bell", "Astrolabe", "Runic Dome"], ["Calling Bell", "Runic Dome", "Astrolabe"]))


class RestProjectionTest(unittest.TestCase):
    def test_compares_unselected_rest_options(self):
        original = {"game_state": {"screen_type": "REST", "screen_state": {
            "has_rested": False, "rest_options": ["rest", "smith", "recall"],
        }}}
        sim = {"screen": 7, "actions": [{"bits": 0}, {"bits": 1}]}
        self.assertEqual(rest_views(original, sim, 7), (["recall", "rest", "smith"], ["rest", "smith"]))

    def test_post_rest_map_actions_are_not_campfire_options(self):
        original = {"game_state": {"screen_type": "REST", "screen_state": {
            "has_rested": True, "rest_options": [],
        }}}
        sim = {"screen": 5, "actions": [{"bits": 0}]}
        self.assertEqual(rest_views(original, sim, 7), ([], []))


class CombatStateProjectionTest(unittest.TestCase):
    def test_class_power_amounts_and_extra_native_power_are_not_ignored(self):
        original = [{"id": "Retain Cards", "amount": 2}, {"id": "Controlled", "amount": 4},
                    {"id": "MasterRealityPower", "amount": -1}]
        cpp = [["RETAIN_CARDS", 1], ["MENTAL_FORTRESS", 4], ["MASTER_REALITY", -1], ["SURROUNDED", -1]]
        want, got = oracle_replay.power_views(original, cpp, oracle_replay.PLAYER_POWER_ALIASES)
        self.assertEqual(want, {"RETAINCARDS": 2, "MENTALFORTRESS": 4, "MASTERREALITY": -1})
        self.assertEqual(got, {**want, "RETAINCARDS": 1, "SURROUNDED": -1})

    def test_cost_keeps_order_and_x_while_normalizing_curse_encoding(self):
        original = [{"id": "Strike", "cost": 0}, {"id": "Strike", "cost": 1},
                    {"id": "Whirlwind", "cost": -1}, {"id": "AscendersBane", "cost": -2}]
        cpp = [{"id": c["id"], "cost_for_turn": cost} for c, cost in zip(original, [1, 0, -2, -3])]
        expected, actual = oracle_replay.combat_state_views(
            {"hand": original, "player": {"powers": []}, "monsters": [], "cards_discarded_this_turn": 1, "times_damaged": 2},
            {"hand": cpp, "player": {"powers": []}, "order": [], "monsters": [], "cards_discarded_this_turn": 2, "times_damaged": 1})
        self.assertEqual((expected["cards_discarded_this_turn"], expected["times_damaged"]), (1, 2))
        self.assertEqual((actual["cards_discarded_this_turn"], actual["times_damaged"]), (2, 1))
        self.assertEqual(expected["cost"], [0, 1, -1, -2])
        self.assertEqual(actual["cost"], [1, 0, -2, -2])

    def test_powers_use_target_order_and_ignore_half_dead_and_gone_monsters(self):
        original = {"hand": [], "cards_discarded_this_turn": 0, "times_damaged": 0, "player": {"powers": [{"id": "Strength", "amount": -2}]},
                    "monsters": [{"is_gone": False, "powers": [{"id": "Weakened", "amount": 1}]},
                                 {"is_gone": False, "half_dead": True}, {"is_gone": True}]}
        cpp = {"hand": [], "cards_discarded_this_turn": 0, "times_damaged": 0, "player": {"powers": [["STRENGTH", -2]]}, "order": [1, 0, -1],
               "monsters": [{"powers": [["WEAK", 9]]}, {"powers": [["WEAK", 2]]}]}
        expected, actual = oracle_replay.combat_state_views(original, cpp)
        self.assertEqual(expected["player"]["STRENGTH"], -2)
        self.assertEqual(expected["player"], actual["player"])
        self.assertEqual(list(expected["monsters"]), [0])
        self.assertEqual(expected["monsters"][0]["WEAK"], 1)
        self.assertEqual(actual["monsters"][0]["WEAK"], 2)


class MacroPotionMaskTest(unittest.TestCase):
    def test_targets_empty_slots_and_use_vs_discard_are_distinct(self):
        game = {"potions": [{"can_use": False, "can_discard": True}, {"can_use": True, "can_discard": True}]}
        mask = [0] * 146
        for i in (50, 56, 75, 76, 79):
            mask[i] = 1
        self.assertEqual(oracle_replay.macro_potion_delta(game, mask), ([55], [50, 56, 79]))


class DeckGridProjectionTest(unittest.TestCase):
    def test_checks_positions_even_for_identical_cards_and_checks_cancel(self):
        cards = [{"id": "Strike_R", "upgrades": 0, "uuid": uid} for uid in ("a", "b")]
        o = {"available_commands": ["choose", "cancel"], "game_state": {"deck": cards, "choice_list": ["strike", "strike"], "screen_state": {"cards": cards, "confirm_up": False}}}
        st = {"screen": 4, "info": {"cards": [{"card": cards[i], "deck_idx": i} for i in (1, 0)], "preview_idx": -1}}
        mask = [0] * 146
        mask[81] = mask[83] = 1  # an extra third slot instead of the second one
        want, got = oracle_replay.deck_grid_views(o, st, mask)
        self.assertNotEqual(want["cards"], got["cards"])
        self.assertEqual((want["choose"], got["choose"]), ([0, 1], [0, 2]))
        self.assertEqual((want["cancel"], got["cancel"]), (True, False))
        o["available_commands"] = ["confirm", "cancel"]
        o["game_state"]["screen_state"]["confirm_up"] = True
        st["info"]["preview_idx"] = 0
        want, got = oracle_replay.deck_grid_views(o, st, mask, picked=1)
        self.assertNotEqual(want["preview"], got["preview"])
        self.assertEqual((want["confirm"], got["confirm"]), (True, False))


class ShopActionMaskTest(unittest.TestCase):
    def test_full_or_sozu_slots_are_not_purchases_and_duplicate_stock_keeps_positions(self):
        potion = {"name": "Regen Potion", "price": 55}
        card = {"name": "Feed", "price": 45}
        original = {"available_commands": ["choose", "leave"], "game_state": {
            "gold": 55, "choice_list": ["purge", "feed", "regen potion", "regen potion"],
            "screen_state": {"purge_available": True, "purge_cost": 55, "cards": [card], "relics": [],
                             "potions": [potion, potion]}, "potions": [{"id": "FairyPotion"}], "relics": []}}
        info = {"cards": [{"price": -1}, card], "relics": [], "potions": [potion, potion]}
        mask = [0] * 146
        for action in (82, 91, 92, 94, 95):
            mask[action] = 1
        actions = [("purge", 0), ("card", 0), ("leave", 0)]
        expected_extra = actions + [("potion", 0), ("potion", 1)]
        self.assertEqual(oracle_replay.shop_action_views(original, info, mask),
                         (sorted(actions), sorted(expected_extra), 2))
        game = original["game_state"]
        game["potions"] = [{"id": "Potion Slot"}]
        self.assertEqual(oracle_replay.shop_action_views(original, info, mask),
                         (sorted(expected_extra), sorted(expected_extra), 0))
        game["relics"] = [{"id": "Sozu"}]
        self.assertEqual(oracle_replay.shop_action_views(original, info, mask),
                         (sorted(actions), sorted(expected_extra), 2))
        game["choice_list"].pop()
        with self.assertRaisesRegex(ValueError, "shop choice list"):
            oracle_replay.shop_action_views(original, info, mask)


class CombatSelectionMaskTest(unittest.TestCase):
    def test_hand_pick_retains_duplicate_positions_and_requires_native_confirmation(self):
        strike = {"id": "Strike_G", "upgrades": 0}
        other = {"id": "Neutralize", "upgrades": 1}
        original = {"available_commands": ["choose", "confirm"], "game_state": {"screen_type": "HAND_SELECT",
                    "screen_state": {"hand": [strike, strike], "selected": [other]}}}
        mask = [0] * 146
        mask[81] = mask[82] = 1  # 81 is the already selected card (native toggle), 83 is wrongly missing.
        want, got = oracle_replay.combat_selection_views(original, {"hand": [other, strike, strike]}, [0], mask)
        self.assertEqual(want, {"cards": [("Strike_G", 0), ("Strike_G", 0)], "selected": [("Neutralize", 1)],
                                "choose": [0, 1], "confirm": True, "cancel": False})
        self.assertEqual(got, {**want, "choose": [0], "confirm": False})

    def test_duplication_waits_for_the_current_selection_and_only_has_one_use_action(self):
        mask = [0] * 146
        mask[50] = mask[51] = 1
        game = {"combat_state": {"player": {"powers": []}, "monsters": []},
                "potions": [{"id": "DuplicationPotion", "can_use": True, "can_discard": True, "requires_target": False}]}
        self.assertEqual(oracle_replay.power_views([], [("DUPLICATION", 1)], oracle_replay.PLAYER_POWER_ALIASES), ({}, {"DUPLICATION": 1}))
        self.assertEqual(oracle_replay.combat_potion_delta(game, [], mask), ([("discard", 0, -1)], [("use", 0, 1)]))

    def test_headbutt_grid_keeps_both_same_name_discard_slots(self):
        a = {"id": "Burn", "upgrades": 0, "uuid": "a"}
        b = {**a, "uuid": "b"}
        original = {"available_commands": ["choose"], "game_state": {"screen_type": "GRID",
                    "screen_state": {"cards": [b, a], "selected_cards": []}, "combat_state": {"discard_pile": [a, b]}}}
        battle = {"select_task": "HEADBUTT", "discard_pile": [a, b]}
        mask = [0] * 146
        mask[81] = 1  # second Burn wrongly missing, and original grid order is reversed
        want, got = oracle_replay.combat_selection_views(original, battle, [], mask)
        self.assertEqual((want["discard_slots"], got["discard_slots"]), ([1, 0], [0, 1]))
        self.assertEqual((want["choose"], got["choose"]), ([0, 1], [0]))

    def test_scry_includes_toggles_and_allows_confirming_zero_picks(self):
        a = {"id": "Strike_P", "upgrades": 0}
        b = {"id": "Defend_P", "upgrades": 1}
        original = {"available_commands": ["choose", "confirm"], "game_state": {"screen_type": "GRID",
                    "screen_state": {"cards": [a, b], "selected_cards": []}}}
        mask = [0] * 146
        mask[81] = mask[82] = mask[145] = 1
        battle = {"draw_pile": [{"id": "Bash", "upgrades": 0}, b, a]}
        expected = {"cards": [("Strike_P", 0), ("Defend_P", 1)], "selected": [],
                    "choose": [0, 1], "confirm": True, "cancel": False}
        self.assertEqual(oracle_replay.combat_selection_views(original, battle, [], mask), (expected, expected))
        original["game_state"]["screen_state"]["selected_cards"] = [b]
        expected["selected"] = [("Defend_P", 1)]
        self.assertEqual(oracle_replay.combat_selection_views(original, battle, [1], mask), (expected, expected))


class CombatPotionMaskTest(unittest.TestCase):
    def test_thrown_potions_can_be_untargeted(self):
        game = {"potions": [{"id": "Explosive Potion", "can_use": True, "can_discard": True,
                              "requires_target": True}],
                "combat_state": {"monsters": [{"is_gone": False}, {"is_gone": False}]}}
        mask = [0] * 146
        mask[50] = mask[75] = 1
        self.assertEqual(oracle_replay.combat_potion_delta(game, [0, 1], mask), ([], []))
        game["potions"][0]["id"] = "SmokeBomb"
        self.assertEqual(oracle_replay.combat_potion_delta(game, [0, 1], mask), ([], []))

    def test_reports_missing_discards_and_extra_uses_in_original_target_order(self):
        game = {"potions": [
                    {"id": "Weak Potion", "can_use": True, "can_discard": True, "requires_target": True},
                    {"id": "FairyPotion", "can_use": False, "can_discard": True, "requires_target": False}],
                "combat_state": {"monsters": [{"is_gone": False}, {"is_gone": False, "half_dead": True},
                                              {"is_gone": False}]}}
        mask = [0] * 146
        for i in (50, 51, 52, 55, 70, 76, 79):
            mask[i] = 1
        self.assertEqual(oracle_replay.combat_potion_delta(game, [2, 0, 1], mask),
                         ([('discard', 0, -1)], [('discard', 4, -1), ('use', 0, 1),
                                                 ('use', 1, -1), ('use', 4, -1)]))


class CombatRelicCounterProjectionTest(unittest.TestCase):
    def test_first_boss_complete_uses_settled_counters_not_next_battle(self):
        original = {"available_commands": ["proceed"], "game_state": {"act": 3, "screen_type": "COMPLETE",
            "relics": [{"id": "Incense Burner", "counter": 5}, {"id": "Letter Opener", "counter": -1}]}}
        sim = {"relics": [{"id": "Incense Burner", "counter": 0, "data": 5},
                          {"id": "Letter Opener", "counter": 0, "data": 0}]}
        expected = {"Incense Burner": 5, "Letter Opener": -1}
        self.assertEqual(oracle_smoke.combat_relic_counter_views(original, sim, boss2_wait=True), (expected, expected))
        self.assertIsNone(oracle_smoke.combat_relic_counter_views(original, sim, boss2_wait=False))

    def test_second_boss_turn_uses_current_counters_and_flags_missing_values(self):
        original = {"available_commands": ["end"], "game_state": {"act": 3, "screen_type": "NONE",
            "relics": [{"id": "Happy Flower", "counter": 2}, {"id": "Velvet Choker", "counter": 0},
                       {"id": "StoneCalendar", "counter": 1}]}}
        sim = {"relics": [{"id": "Happy Flower", "counter": 2, "data": 1},
                          {"id": "Velvet Choker", "counter": 1, "data": 0}, {"id": "StoneCalendar", "data": 0}]}
        self.assertEqual(oracle_smoke.combat_relic_counter_views(original, sim, boss2_wait=False),
                         ({"Happy Flower": 2, "Velvet Choker": 0, "StoneCalendar": 1},
                          {"Happy Flower": 2, "Velvet Choker": 1, "StoneCalendar": None}))


class WingedBootsProjectionTest(unittest.TestCase):
    def test_reports_raw_remaining_charges_and_missing_counter(self):
        for original, simulated, expected in ((None, None, None), (1, 1, (1, 1)),
                                               (-2, -1, (-2, -1)), (-2, None, (-2, None))):
            with self.subTest(original=original, simulated=simulated):
                reply = {"game_state": {"relics": [] if original is None else [
                    {"id": "WingedGreaves", "counter": original}]}}
                sim = {"relics": [] if simulated is None else [{"id": "WingedGreaves", "counter": simulated}]}
                self.assertEqual(oracle_smoke.winged_boots_views(reply, sim), expected)


class KeyProjectionTest(unittest.TestCase):
    def test_direct_original_fields_do_not_require_a_recorder(self):
        original = {"game_state": {"screen_type": "MAP", "keys": {"ruby": False, "emerald": False, "sapphire": True},
                                   "emerald_node": {"x": 2, "y": 8}}}
        want = {"keys": [False, False, True], "burning_elite": [2, 8]}
        self.assertEqual(key_views(original, want), (want, want))
        original["game_state"]["combat_state"] = {"player": {"stance": "Calm"}}
        self.assertEqual(stance_views(original, {"battle": {"stance": 1}}), ("CALM", "CALM"))

    def test_extended_capture_does_not_accept_missing_fields_or_recorder_fallback(self):
        from tools.oracle_smoke import validate_observation_extension

        state = {"observation_extension": 1, "keys": {"ruby": False, "emerald": False, "sapphire": False},
                 "emerald_node": {"x": 2, "y": 8}, "combat_state": {"player": {"stance": "Calm"}}}
        original = {"in_game": True, "game_state": state, "recorder": {"stance": "Calm"}}
        validate_observation_extension(original)
        state["combat_state"]["player"].clear()
        with self.assertRaisesRegex(ValueError, "stance"):
            validate_observation_extension(original)
        del state["keys"]["ruby"]
        with self.assertRaisesRegex(ValueError, "key/map"):
            validate_observation_extension(original)

    def test_schema_two_requires_explicit_card_damage_fields(self):
        from tools.oracle_smoke import validate_observation_extension

        state = {"observation_extension": 2, "keys": {"ruby": False, "emerald": False, "sapphire": False},
                 "emerald_node": {}, "combat_state": {"player": {"stance": "Neutral"},
                 "hand": [{"id": "Gash", "base_damage": 3, "damage": 3}]}}
        original = {"in_game": True, "game_state": state}
        validate_observation_extension(original)
        state["observation_extension"] = True
        with self.assertRaisesRegex(ValueError, "key/map"):
            validate_observation_extension(original)
        state["observation_extension"] = 2
        del state["combat_state"]["hand"][0]["damage"]
        with self.assertRaisesRegex(ValueError, "card damage"):
            validate_observation_extension(original)

    def test_schema_three_requires_both_card_block_fields_on_live_hand(self):
        card = dict(id="Genetic Algorithm", base_damage=-1, damage=-1, base_block=1, block=0)
        state = dict(observation_extension=3, keys=dict(ruby=False, emerald=False, sapphire=False), emerald_node={},
                     combat_state=dict(player=dict(stance="Neutral"), hand=[card]))
        reply = dict(in_game=True, game_state=state)
        oracle_smoke.validate_observation_extension(reply, required=3)
        for field in ("base_block", "block"):
            good = card.pop(field)
            with self.assertRaisesRegex(ValueError, "block"):
                oracle_smoke.validate_observation_extension(reply, required=3)
            card[field] = False
            with self.assertRaisesRegex(ValueError, "block"):
                oracle_smoke.validate_observation_extension(reply, required=3)
            card[field] = good
        state['observation_extension'] = 2
        with self.assertRaisesRegex(ValueError, 'extension 3'):
            oracle_smoke.validate_observation_extension(reply, required=3)

    def test_compares_all_keys_and_the_visible_burning_elite_on_the_map(self):
        original = {"game_state": {"screen_type": "MAP"}, "recorder": {
            "keys": {"ruby": True, "emerald": False, "sapphire": True}, "emerald_node": {"x": 2, "y": 8},
        }}
        sim = {"keys": [True, False, False], "burning_elite": [3, 8]}
        want, got = key_views(original, sim)
        self.assertEqual(want, {"keys": [True, False, True], "burning_elite": [2, 8]})
        self.assertEqual(got, sim)

    def test_consumed_key_ignores_historical_marker_from_original(self):
        original = {"game_state": {"screen_type": "MAP"}, "recorder": {
            "keys": {"ruby": False, "emerald": True, "sapphire": False}, "emerald_node": {"x": 2, "y": 8},
        }}
        sim = {"keys": [False, True, False], "burning_elite": None}
        self.assertEqual(key_views(original, sim), ({"keys": sim["keys"]}, {"keys": sim["keys"]}))


class MapProjectionTest(unittest.TestCase):
    def test_act_four_heart_is_a_boss_choice_even_with_an_in_grid_column(self):
        original = {"game_state": {"act": 4, "screen_type": "MAP", "screen_state": {
            "current_node": {"x": 3, "y": 2}, "boss_available": True, "next_nodes": [],
        }}}
        sim = {"screen": 5, "map_x": 3, "map_y": 2, "info": {"map_nodes": [[3, 3, "B", []]]},
               "actions": [{"bits": 3}]}
        self.assertEqual(map_views(original, sim, 5), ({"current": [3, 2], "destinations": ["boss"]},
                                                       {"current": [3, 2], "destinations": ["boss"]}))
    def test_act_entry_ignores_the_original_placeholder_for_previous_act(self):
        original = {"game_state": {"act": 3, "screen_type": "MAP", "map": [], "screen_state": {
            "first_node_chosen": False, "current_node": {"x": -1, "y": 15}, "boss_available": False,
            "next_nodes": [{"x": 0, "y": 0}, {"x": 6, "y": 0}],
        }}}
        sim = {"screen": 5, "map_x": -1, "map_y": -1, "info": {"map_nodes": []},
               "actions": [{"bits": 0}, {"bits": 6}]}
        want, got = map_views(original, sim, 5)
        self.assertEqual(want, got)
    def test_compares_unselected_legal_destinations(self):
        original = {"game_state": {"act": 1, "screen_type": "MAP", "map": [], "screen_state": {
            "current_node": {"x": 3, "y": 1}, "boss_available": False,
            "next_nodes": [{"x": 2, "y": 2}, {"x": 4, "y": 2}],
        }}}
        sim = {"act": 1, "screen": 5, "map_x": 3, "map_y": 1, "info": {"map_nodes": []},
               "actions": [{"bits": 2}]}
        want, got = map_views(original, sim, 5)
        self.assertEqual(want["destinations"], [2, 4])
        self.assertEqual(got["destinations"], [2])

    def test_boss_link_is_separate_from_normal_graph_edges(self):
        original = {"game_state": {"act": 1, "screen_type": "MAP", "map": [
            {"x": 2, "y": 14, "symbol": "R", "children": [{"x": 3, "y": 16}]},
        ], "screen_state": {"current_node": {"x": 2, "y": 14}, "boss_available": True, "next_nodes": []}}}
        sim = {"act": 1, "screen": 5, "map_x": 2, "map_y": 14, "info": {"map_nodes": [[2, 14, "R", []]]},
               "actions": [{"bits": 0}]}
        want, got = map_views(original, sim, 5)
        self.assertEqual(want["destinations"], ["boss"])
        self.assertEqual(want, got)

    def test_unselected_rooms_and_edges_remain_visible_in_projection(self):
        original = {"game_state": {"act": 1, "screen_type": "MAP", "map": [
            {"x": 2, "y": 1, "symbol": "M", "children": [{"x": 1, "y": 2}, {"x": 2, "y": 2}]},
        ], "screen_state": {"current_node": {"x": 2, "y": 1}, "boss_available": False,
                            "next_nodes": [{"x": 1, "y": 2}, {"x": 2, "y": 2}]}}}
        sim = {"act": 1, "screen": 5, "map_x": 2, "map_y": 1, "info": {"map_nodes": [[2, 1, "M", [2]]]},
               "actions": [{"bits": 1}, {"bits": 2}]}
        want, got = map_views(original, sim, 5)
        self.assertEqual(want["destinations"], got["destinations"])
        self.assertEqual(want["rooms"], [[2, 1, "M", [1, 2]]])
        self.assertNotEqual(want["rooms"], got["rooms"])


class CardOfferProjectionTest(unittest.TestCase):
    def test_unselected_upgraded_offer_is_compared_in_order(self):
        cut = {"id": "CutThroughFate", "upgrades": 0}
        wheel = {"id": "WheelKick", "upgrades": 1}
        original = state("CARD_REWARD", 11, [cut, wheel])
        sim = {"info": {"cards": [[cut, {**wheel, "upgrades": 0}]]}}
        want, got = card_offer_views(original, sim, 0)
        self.assertEqual(want, [["CutThroughFate", 0], ["WheelKick", 1]])
        self.assertEqual(got, [["CutThroughFate", 0], ["WheelKick", 0]])

    def test_present_original_offer_requires_an_active_simulated_offer(self):
        original = state("CARD_REWARD", 11, [{"id": "Worship", "upgrades": 0}])
        self.assertEqual(card_offer_views(original, {"info": {}}, None), ([["Worship", 0]], None))

    def test_combat_checks_playable_hand_slots_and_end_turn(self):
        original = {"available_commands": ["play", "end"], "game_state": {"combat_state": {"hand": [
            {"is_playable": True}, {"is_playable": True}, {"is_playable": False},
        ]}}}
        sim = {"battle": {"valid": [[0, 1, 0], [0, 1, 1], [4, 0, 0]]}}
        want, got = combat_choice_views(original, sim)
        self.assertEqual(want, {"hand_slots": [0, 1], "end_turn": True})
        self.assertEqual(got, {"hand_slots": [1], "end_turn": True})

    def test_targeted_card_has_no_legal_action_when_the_only_monster_is_reviving(self):
        original = {"available_commands": ["play", "end"], "game_state": {"combat_state": {
            "hand": [{"is_playable": True, "has_target": False}, {"is_playable": True, "has_target": True}],
            "monsters": [{"is_gone": True, "half_dead": True}],
        }}}
        sim = {"battle": {"hand": [{"target": False}, {"target": True}], "order": [0],
                          "valid": [[0, 0, 0], [4, 0, 0]]}}
        expected = {"hand_slots": [0], "end_turn": True, "card_targets": []}
        self.assertEqual(combat_choice_views(original, sim), (expected, expected))

    def test_compares_presented_target_not_its_simulation_slot(self):
        original = {"available_commands": ["play", "end"], "game_state": {"combat_state": {
            "hand": [{"is_playable": True, "has_target": True}],
            "monsters": [{"is_gone": False}, {"is_gone": True}, {"is_gone": False}],
        }}}
        sim = {"battle": {"hand": [{"target": True}], "order": [2, -1, 0],
                          "valid": [[0, 0, 2], [4, 0, 0]]}}
        want, got = combat_choice_views(original, sim)
        self.assertEqual(want["card_targets"], [[0, 0], [0, 2]])
        self.assertEqual(got["card_targets"], [[0, 0]])

    def test_combat_offer_compares_unchosen_cards_and_skip_from_battle(self):
        offering = {"id": "Offering", "upgrades": 0}
        double_tap = {"id": "Double Tap", "upgrades": 0}
        burning_pact = {"id": "Burning Pact", "upgrades": 0}
        original = state("CARD_REWARD", 11, [double_tap, offering, burning_pact])
        original["game_state"]["room_phase"] = "COMBAT"
        original["game_state"]["screen_state"]["skip_available"] = True
        sim = {"battle": {"card_offer": [burning_pact, offering, double_tap],
                          "valid": [[2, 0, 0], [2, 1, 0], [2, 2, 0]]}}
        want, got = card_offer_views(original, sim, None)
        self.assertEqual(want, {"cards": [["Double Tap", 0], ["Offering", 0], ["Burning Pact", 0]],
                                "skip_available": True})
        self.assertEqual(got, {"cards": [["Burning Pact", 0], ["Offering", 0], ["Double Tap", 0]],
                               "skip_available": False})
        self.assertEqual(card_offer_views(original, {"info": {"cards": [[]]}}, 0), (want, None))


class RewardTrayProjectionTest(unittest.TestCase):
    def test_recovered_gold_stays_a_separate_claim_with_its_original_amount(self):
        original = {"game_state": {"screen_type": "COMBAT_REWARD", "screen_state": {"rewards": [
            {"reward_type": "STOLEN_GOLD", "gold": 40}, {"reward_type": "GOLD", "gold": 12},
        ]}}}
        want, got = reward_tray_views(original, {"gold": [40, 12]}, [("gold", 0), ("gold", 1)])
        self.assertEqual(want, [["gold", 40], ["gold", 12]])
        self.assertEqual(want, got)
    def test_unclaimed_rewards_include_amount_ids_and_key(self):
        original = {"game_state": {"screen_type": "COMBAT_REWARD", "screen_state": {"rewards": [
            {"reward_type": "GOLD", "gold": 19}, {"reward_type": "RELIC", "relic": {"id": "Anchor"}},
            {"reward_type": "SAPPHIRE_KEY"}, {"reward_type": "POTION", "potion": {"id": "Weak Potion"}},
            {"reward_type": "CARD"},
        ]}}}
        info = {"gold": [20], "relics": ["Anchor"], "potions": ["Weak Potion"]}
        slots = [("gold", 0), ("relic", 0), ("potion", 0), ("card", 0)]
        want, got = reward_tray_views(original, info, slots)
        self.assertEqual(want, [["gold", 19], ["relic", "Anchor"], ["sapphire_key"],
                                ["potion", "Weak Potion"], ["card"]])
        self.assertEqual(got, [["gold", 20], ["relic", "Anchor"], ["potion", "Weak Potion"], ["card"]])


class RecordedTraceTest(unittest.TestCase):
    def test_complete_expected_prefix_loads(self):
        trace = io.StringIO('{"type":"header","seed":"3","character":"WATCHER","ascension":20}\n'
                            '{"step":1,"command":"start WATCHER 20 3","original":{}}\n')
        header, rows = read_recording(trace, 1)
        self.assertEqual(header["seed"], "3")
        self.assertEqual(rows[0]["step"], 1)

    def test_short_prefix_fails_before_comparison(self):
        trace = io.StringIO('{"type":"header"}\n'
                            '{"step":1,"command":"start WATCHER 20 3","original":{}}\n')
        with self.assertRaisesRegex(ValueError, "expected 2 recorded decisions, found 1"):
            read_recording(trace, 2)

    def test_out_of_order_steps_are_rejected(self):
        trace = io.StringIO('{"type":"header","seed":"3","character":"WATCHER","ascension":20}\n'
                            '{"step":2,"command":"choose 0","original":{}}\n')
        with self.assertRaisesRegex(ValueError, "invalid decision 1"):
            read_recording(trace, 1)


class ReplayProfileTest(unittest.TestCase):
    def test_unlocked_capture_keeps_act_four_without_external_profile_files(self):
        header = {"profile": "unlocked_act4", "seed": "3", "ascension": 20}
        self.assertEqual(simulator_header(header), {"seed": "3", "ascension": 20})
        self.assertEqual(header["profile"], "unlocked_act4")

    def test_unknown_profile_is_not_silently_replayed_with_act_four(self):
        with self.assertRaisesRegex(ValueError, "unsupported truth profile"):
            simulator_header({"profile": "unlocked"})


class NoSLRecordingTest(unittest.TestCase):
    def test_single_start_and_forward_actions_are_allowed(self):
        require_nosl_commands([{"command": c} for c in ("start WATCHER 20 3", "choose 0", "play 4 0", "state", "end")])

    def test_restarts_debug_commands_and_ui_bypasses_are_rejected(self):
        for command in ("start WATCHER 20 3", "load", "rec_heal", "rec_strength", "key escape", "click left 100 100"):
            with self.subTest(command=command), self.assertRaisesRegex(ValueError, "NoSL.*decision 3"):
                require_nosl_commands([{"command": "start WATCHER 20 3"}, {"command": "choose 0"}, {"command": command}])

    def test_console_setup_is_diagnostic_only(self):
        row = '{"step":1,"command":"console hand add Night Terror","original":{}}'
        with self.assertRaisesRegex(ValueError, 'diagnostic'):
            read_recording(iter(['{"type":"header"}', row]), 1)

    def test_mid_run_capture_is_not_a_nosl_run(self):
        with self.assertRaisesRegex(ValueError, "NoSL.*start"):
            require_nosl_commands([{"command": "choose 0"}])


class FullRunTimingTest(unittest.TestCase):
    def test_heart_complete_agrees_with_simulator_victory_without_another_click(self):
        original = {"game_state": {"screen_type": "COMPLETE", "act": 4, "floor": 56,
                                   "room_type": "MonsterRoomBoss"}}
        self.assertEqual(outcome_views(original, {"outcome": 2}), ("victory", "victory"))
        rows = [{"original": {}}, {"original": original, "original_ns": 10, "sim_ns": 1}]
        self.assertEqual(full_run_timing(rows), ("victory", 4, 56, 1, 10, 1))

    def test_first_act_three_boss_complete_is_not_a_terminal_result(self):
        original = {"game_state": {"screen_type": "COMPLETE", "act": 3, "floor": 50,
                                   "room_type": "MonsterRoomBoss"}}
        self.assertIsNone(terminal_outcome(original))
        self.assertIsNone(outcome_views(original, {"outcome": 1}))
    def test_diagnostic_run_cannot_be_reported_as_full_run_benchmark(self):
        with self.assertRaisesRegex(ValueError, "diagnostic trace"):
            full_run_timing([], mode="diagnostic")
    def test_reports_when_the_simulator_is_still_active_at_original_defeat(self):
        original = {"game_state": {"screen_type": "GAME_OVER", "screen_state": {"victory": False}}}
        self.assertEqual(outcome_views(original, {"outcome": 1}), ("defeat", "active"))
    def test_reports_only_from_after_start_through_result_screen(self):
        rows = [
            {"original": state("EVENT", 10), "original_ns": 100, "sim_ns": 100},
            {"original": state("MAP", 10), "original_ns": 20, "sim_ns": 2},
            {"original": {"game_state": {"screen_type": "GAME_OVER", "floor": 9, "act": 1,
                                         "screen_state": {"victory": False}}}, "original_ns": 80, "sim_ns": 3},
            {"original": {"in_game": False}, "original_ns": 100, "sim_ns": 100},
        ]
        self.assertEqual(full_run_timing(rows), ("defeat", 1, 9, 2, 100, 5))

    def test_victory_records_act_four(self):
        rows = [{"original": state("EVENT", 10)},
                {"original": {"game_state": {"screen_type": "GAME_OVER", "floor": 57, "act": 4,
                                             "screen_state": {"victory": True}}}, "original_ns": 10, "sim_ns": 1}]
        self.assertEqual(full_run_timing(rows), ("victory", 4, 57, 1, 10, 1))

    def test_prefix_at_low_hp_cannot_report_a_full_run(self):
        with self.assertRaisesRegex(ValueError, "no original-game result screen"):
            full_run_timing([{"original": state("EVENT", 10)}, {"original": state("NONE", 10)}])


if __name__ == "__main__":
    unittest.main()
