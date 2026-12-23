import json
from pathlib import Path
import subprocess
import unittest


REPLAY = Path(__file__).resolve().parents[1] / "build" / "sts_replay"
CAPACITY = REPLAY.with_name("sts_capacity_check")


@unittest.skipUnless(CAPACITY.is_file(), "requires the built sts_capacity_check executable")
class NativeCapacityTest(unittest.TestCase):
    def check_case(self, case):
        result = subprocess.run([CAPACITY, case], capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_genetic_block_uses_each_hand_copy_before_growth(self):
        self.check_case("genetic")

    def test_claw_damage_preview_keeps_same_name_growth_on_its_hand_row(self):
        self.check_case("claw")

    def test_ritual_dagger_damage_preview_uses_total_damage_and_growth(self):
        self.check_case("ritual_dagger")

    def test_glass_knife_damage_preview_tracks_both_hits_and_decay(self):
        self.check_case("glass_knife")

    def test_shining_light_shows_only_visible_cost_and_reward_without_rolling(self):
        self.check_case("shining_light")

    def test_reward_boundary(self):
        self.check_case('policy')

    def test_public_equivalence(self):
        self.check_case('policy_combat')

    def test_choice_table_overflow_is_rejected_instead_of_truncated(self):
        self.check_case("choice_overflow")

    def test_sozu_skips_map_rolls_but_blocks_combat_delivery_only(self):
        self.check_case("sozu")

    def test_potion_belt_preserves_slots_and_rolls_for_capacity_not_vacancies(self):
        self.check_case("belt")

    def test_bark_skill_at_nine_adds_one_free_copy_to_each_pile(self):
        self.check_case("nine")

    def test_bark_skill_at_ten_discards_both_free_copies(self):
        self.check_case("ten")


@unittest.skipUnless(REPLAY.is_file(), "requires the built sts_replay executable")
class NativeBoundaryTest(unittest.TestCase):
    def test_neow_rounds_the_max_hp_loss_not_the_remaining_hp(self):
        # Silent A20 seed 78 (decimal 253): Neow offers a rare relic for 6 max HP.
        commands = [{"op": "reset", "seed": "253", "asc": 20, "character": "SILENT"},
                    {"op": "env", "a": 83}]
        result = subprocess.run([REPLAY], input="".join(json.dumps(c) + "\n" for c in commands),
                                capture_output=True, text=True, timeout=5, check=True)
        before, after = map(json.loads, result.stdout.splitlines())
        self.assertTrue(after["ok"], after)
        self.assertEqual((before["state"]["max_hp"], after["state"]["max_hp"], after["state"]["hp"]),
                         (66, 60, 59))

    def test_brew_rolls_during_discard_and_fills_slots_when_selection_resolves(self):
        # Silent 1C takes two Neow potions, plays Survivor and picks the first card.
        commands = [{"op": "reset", "seed": "47", "asc": 20, "character": "SILENT"}]
        commands.extend({"op": "env", "a": a} for a in (82, 81, 81, 82, 81, 30, 81))
        commands.extend({"op": "env", "a": a, "multi_sel": [0]} for a in (55, 50, 145))
        result = subprocess.run([REPLAY], input="".join(json.dumps(c) + "\n" for c in commands),
                                capture_output=True, text=True, timeout=5, check=True)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertTrue(all(r["ok"] for r in replies), replies[-1].get("error"))
        picked, brew, ghost, confirmed = [r["state"]["battle"] for r in replies[-4:]]
        self.assertEqual(picked["rng"]["potionRng"]["counter"], 3)
        self.assertEqual(brew["rng"]["potionRng"]["counter"], 24)
        self.assertEqual(brew["potions"], ["GhostInAJar", "EMPTY_POTION_ID"])
        self.assertEqual(ghost["potions"], ["EMPTY_POTION_ID"] * 2)
        self.assertEqual([r["env"]["multi_sel"] for r in replies[-4:]], [[0], [0], [0], []])
        self.assertEqual(confirmed["rng"]["potionRng"], brew["rng"]["potionRng"])
        self.assertEqual(confirmed["potions"], ["Regen Potion", "SteroidPotion"])

    def test_calling_bell_waits_for_confirm_before_adding_curse_or_drawing_rewards(self):
        commands = [{"op": "reset", "seed": "24", "character": "IRONCLAD", "asc": 20},
                    {"op": "env", "a": 84, "obs": True}, {"op": "env", "a": 81}, {"op": "env", "a": 145}]
        result = subprocess.run([REPLAY], input="".join(json.dumps(c) + "\n" for c in commands),
                                capture_output=True, text=True, timeout=5, check=True)
        start, preview, invalid, confirmed = map(json.loads, result.stdout.splitlines())
        self.assertEqual(preview["state"]["screen"], 11)
        self.assertEqual([i for i, valid in enumerate(preview["mask"]) if valid], [145])
        self.assertFalse(invalid["ok"])
        self.assertEqual(preview["state"]["deck"], start["state"]["deck"])
        self.assertEqual(preview["state"]["rng"]["cardRng"], start["state"]["rng"]["cardRng"])
        self.assertEqual([c["id"] for c in confirmed["state"]["deck"]],
                         [c["id"] for c in start["state"]["deck"]] + ["CurseOfTheBell"])
        self.assertEqual(confirmed["state"]["screen"], 2)
        self.assertEqual(len(confirmed["state"]["info"]["relics"]), 3)
        self.assertNotEqual(confirmed["state"]["rng"]["cardRng"], preview["state"]["rng"]["cardRng"])

    def test_preview_cancel_restores_choices_without_spending_card_rng(self):
        with subprocess.Popen([REPLAY], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as replay:
            try:
                def request(**payload):
                    replay.stdin.write(json.dumps(payload) + "\n")
                    replay.stdin.flush()
                    response = replay.stdout.readline()
                    self.assertTrue(response, "replay executable did not reply")
                    return json.loads(response)

                self.assertTrue(request(op="reset", character="IRONCLAD", asc=20, seed="3089522")["ok"])
                grid = request(op="env", a=81, obs=True)
                self.assertTrue(grid["ok"], grid)
                self.assertTrue(grid["state"]["info"]["confirmable"])
                self.assertEqual(grid["mask"][81:91], [1] * 10)
                self.assertEqual(grid["mask"][145], 0)
                preview = request(op="env", a=81, obs=True)
                self.assertTrue(preview["ok"], preview)
                self.assertEqual(preview["state"]["info"]["preview_idx"], 0)
                self.assertEqual([i for i, valid in enumerate(preview["mask"]) if valid], [81, 145])
                self.assertFalse(request(op="env", a=86)["ok"])
                back = request(op="env", a=81, obs=True)
                self.assertTrue(back["ok"], back)
                self.assertEqual(back["state"], grid["state"])
                self.assertEqual(back["obs"], grid["obs"])
                self.assertEqual(back["mask"], grid["mask"])
                self.assertEqual(request(op="env", a=86)["state"]["info"]["preview_idx"], 5)
                fixed = request(op="env", a=145)["state"]
                self.assertEqual(fixed["screen"], 5)  # MAP (CommunicationMod's Neow leave is navigation)
                self.assertEqual(sum(c["id"] == "Defend_R" for c in fixed["deck"]), 3)
                self.assertEqual(sum(c["id"] == "Strike_R" for c in fixed["deck"]), 5)
            finally:
                replay.stdin.close()
