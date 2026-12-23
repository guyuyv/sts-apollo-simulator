import copy
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.oracle_replay import (claw_card_delta, claw_card_rows, genetic_block_delta, genetic_block_rows,
                              glass_knife_card_delta, glass_knife_card_rows, read_recording,
                              ritual_dagger_card_delta, ritual_dagger_card_rows,
                              shining_light_delta, shining_light_rows)
from tools.oracle_smoke import simulator_header


ROOT = Path(__file__).resolve().parents[1]
TRACE = ROOT / 'tests/fixtures/a20-diagnostic/defect-32-boss2-fruit.jsonl.gz'
CLAW_TRACE = ROOT / 'tests/fixtures/a20-terminal/defect-42003.jsonl.gz'
ENTER = dict(option='enter', enabled=True, action=81, lose_hp=21, upgrade_random_count=2)
LEAVE = dict(option='leave', enabled=True, action=82, lose_hp=None, upgrade_random_count=None)


class PlayReferenceTest(unittest.TestCase):
    def test_native_slots_are_not_visible_rows(self):
        from tools.oracle_replay import play_reference_delta
        original = dict(available_commands=['end', 'play'], game_state=dict(combat_state=dict(
            hand=[dict(is_playable=True, has_target=True), dict(is_playable=True, has_target=False)],
            monsters=[dict(is_gone=False, half_dead=False), dict(is_gone=True, half_dead=False)])))
        battle = dict(input_state=1, order=[2, 0], hand=[dict(target=True), dict(target=False)])
        mask = [0] * 146
        mask[2] = mask[5] = 1
        self.assertEqual(play_reference_delta(original, battle, mask), ([], []))
        mask[0], mask[2] = 1, 0
        self.assertEqual(play_reference_delta(original, battle, mask), ([(0, 0)], [(0, 1)]))
        original['available_commands'].remove('play')
        self.assertEqual(play_reference_delta(original, battle, mask), ([], [(0, 1), (1, -1)]))


class ClawCardObservationTest(unittest.TestCase):
    def setUp(self):
        self.original = {'game_state': {'observation_extension': 2, 'combat_state': {'hand': [
            {'id': 'Strike_B', 'base_damage': 6, 'damage': 6},
            {'id': 'Gash', 'base_damage': 3, 'damage': 5},
            {'id': 'Gash', 'base_damage': 7, 'damage': 9},
        ]}}}
        self.cpp = [
            {'hand_index': 1, 'base_damage': 3, 'card_damage': 5, 'damage_by_target': [7, None, None, None, None]},
            {'hand_index': 2, 'base_damage': 7, 'card_damage': 9, 'damage_by_target': [13, None, None, None, None]},
        ]

    def test_original_claw_rows_keep_duplicate_positions_and_visible_values(self):
        self.assertEqual(claw_card_rows(self.original), [
            {'hand_index': 1, 'base_damage': 3, 'card_damage': 5},
            {'hand_index': 2, 'base_damage': 7, 'card_damage': 9},
        ])
        self.assertEqual(claw_card_delta(self.original, self.cpp), [])

    def test_normal_combat_without_combat_state_is_not_silently_skipped(self):
        original = {"available_commands": ["end"], "game_state": {"screen_type": "COMBAT"}}
        with self.assertRaisesRegex(ValueError, "combat state"):
            claw_card_rows(original)

    def test_delta_reports_value_and_row_differences_both_ways(self):
        wrong = [dict(self.cpp[0], card_damage=4), dict(self.cpp[1], hand_index=4)]
        delta = claw_card_delta(self.original, wrong)
        self.assertIn('card_damage', str(delta))
        self.assertIn('original-only Claw', str(delta))
        self.assertIn('C++-only Claw', str(delta))

    def test_old_schema_and_missing_or_invalid_values_are_not_filled_in(self):
        legacy = copy.deepcopy(self.original)
        legacy['game_state']['observation_extension'] = 1
        with self.assertRaisesRegex(ValueError, 'extension 2'):
            claw_card_rows(legacy)
        del self.original['game_state']['combat_state']['hand'][1]['damage']
        with self.assertRaisesRegex(ValueError, 'damage'):
            claw_card_rows(self.original)


class GeneticAlgorithmBlockObservationTest(unittest.TestCase):
    def setUp(self):
        self.original = {'game_state': {'observation_extension': 3, 'combat_state': {'hand': [
            {'id': 'Strike_B', 'base_block': 0, 'block': 0},
            {'id': 'Genetic Algorithm', 'base_block': 1, 'block': 3, 'misc': 99},
            {'id': 'Genetic Algorithm', 'base_block': 7, 'block': 6},
        ]}}}
        self.cpp = [
            {'hand_index': 1, 'base_block': 1, 'card_block': 3},
            {'hand_index': 2, 'base_block': 7, 'card_block': 6},
        ]

    def test_original_genetic_rows_keep_duplicate_positions_and_visible_block_values(self):
        self.assertEqual(genetic_block_rows(self.original), [
            {'hand_index': 1, 'base_block': 1, 'card_block': 3},
            {'hand_index': 2, 'base_block': 7, 'card_block': 6},
        ])
        self.assertEqual(genetic_block_delta(self.original, self.cpp), [])

    def test_normal_combat_without_combat_state_is_not_silently_skipped(self):
        original = {'available_commands': ['end'], 'game_state': {'screen_type': 'COMBAT'}}
        with self.assertRaisesRegex(ValueError, 'combat state'):
            genetic_block_rows(original)
        self.assertIsNone(genetic_block_rows({'game_state': {'screen_type': 'MAP'}}))

    def test_schema_three_and_real_integer_block_fields_are_required_without_misc(self):
        legacy = copy.deepcopy(self.original)
        legacy['game_state']['observation_extension'] = 2
        with self.assertRaisesRegex(ValueError, 'extension 3'):
            genetic_block_rows(legacy)
        for field in ('base_block', 'block'):
            missing = copy.deepcopy(self.original)
            del missing['game_state']['combat_state']['hand'][1][field]
            missing['game_state']['combat_state']['hand'][1]['misc'] = 5
            with self.subTest(field=field, case='missing'), self.assertRaisesRegex(ValueError, field):
                genetic_block_rows(missing)
            for value in (False, True, 1.0, None, '1'):
                broken = copy.deepcopy(self.original)
                broken['game_state']['combat_state']['hand'][1][field] = value
                with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, field):
                    genetic_block_rows(broken)

    def test_delta_reports_value_and_row_differences_both_ways(self):
        wrong = [dict(self.cpp[0], card_block=4), dict(self.cpp[1], hand_index=4)]
        delta = genetic_block_delta(self.original, wrong)
        self.assertIn('card_block', str(delta))
        self.assertIn('original-only Genetic Algorithm', str(delta))
        self.assertIn('C++-only Genetic Algorithm', str(delta))

    def test_missing_or_non_integer_cpp_fields_fail_the_comparison(self):
        for bad in ({'hand_index': 1, 'base_block': 1},
                    {'hand_index': 1, 'base_block': True, 'card_block': 3},
                    {'hand_index': 1, 'base_block': 1, 'card_block': 3.0},
                    {'hand_index': 1, 'base_block': 1, 'card_block': '3'}):
            with self.subTest(row=bad):
                self.assertTrue(genetic_block_delta(self.original, [bad, self.cpp[1]]))

    def test_duplicate_or_invalid_cpp_rows_raise(self):
        for rows in ([self.cpp[0], self.cpp[0]],
                     [{'hand_index': True, 'base_block': 1, 'card_block': 3}],
                     ['not-a-row'],
                     [{'base_block': 1, 'card_block': 3}]):
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, 'Genetic Algorithm rows'):
                genetic_block_delta(self.original, rows)
        with self.assertRaisesRegex(ValueError, 'C\\+\\+ Genetic Algorithm rows'):
            genetic_block_delta(self.original, None)


class DynamicDamageCardObservationCases:
    label = None
    ids = ()
    rows_fn = staticmethod(None)
    delta_fn = staticmethod(None)

    def setUp(self):
        self.original = {'game_state': {'observation_extension': 3, 'combat_state': {'hand': [
            {'id': 'Strike_B', 'base_damage': 6, 'damage': 6},
            *[{'id': card_id, 'base_damage': 15 + 12 * i, 'damage': 18 + 12 * i}
              for i, card_id in enumerate(self.ids)],
        ]}}}
        self.cpp = [{'hand_index': 1 + i, 'base_damage': 15 + 12 * i, 'card_damage': 18 + 12 * i}
                    for i in range(len(self.ids))]

    def rows(self, original):
        return self.rows_fn(original)

    def delta(self, original, cpp_rows):
        return self.delta_fn(original, cpp_rows)

    def test_original_rows_keep_positions_spellings_and_visible_damage(self):
        self.assertEqual(self.rows(self.original), self.cpp)
        self.assertEqual(self.delta(self.original, self.cpp), [])

    def test_normal_combat_without_combat_state_is_not_silently_skipped(self):
        original = {'available_commands': ['end'], 'game_state': {'screen_type': 'COMBAT'}}
        with self.assertRaisesRegex(ValueError, 'combat state'):
            self.rows(original)
        self.assertIsNone(self.rows({'game_state': {'screen_type': 'MAP'}}))

    def test_schema_three_and_real_integer_damage_fields_are_required(self):
        legacy = copy.deepcopy(self.original)
        legacy['game_state']['observation_extension'] = 2
        with self.assertRaisesRegex(ValueError, 'extension 3'):
            self.rows(legacy)
        for field in ('base_damage', 'damage'):
            missing = copy.deepcopy(self.original)
            del missing['game_state']['combat_state']['hand'][1][field]
            with self.subTest(field=field, case='missing'), self.assertRaisesRegex(ValueError, field):
                self.rows(missing)
            for value in (False, True, 1.0, None, '1'):
                broken = copy.deepcopy(self.original)
                broken['game_state']['combat_state']['hand'][1][field] = value
                with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, field):
                    self.rows(broken)

    def test_delta_reports_value_and_row_differences_both_ways(self):
        value_delta = self.delta(self.original, [dict(self.cpp[0], card_damage=4), *self.cpp[1:]])
        self.assertIn('card_damage', str(value_delta))
        row_delta = self.delta(self.original, [dict(row, hand_index=9 + i) for i, row in enumerate(self.cpp)])
        self.assertIn(f'original-only {self.label}', str(row_delta))
        self.assertIn(f'C++-only {self.label}', str(row_delta))

    def test_missing_or_non_integer_cpp_fields_fail_the_comparison(self):
        for bad in ({'hand_index': 1, 'base_damage': 15},
                    {'hand_index': 1, 'base_damage': True, 'card_damage': 18},
                    {'hand_index': 1, 'base_damage': 15, 'card_damage': 18.0},
                    {'hand_index': 1, 'base_damage': 15, 'card_damage': '18'}):
            with self.subTest(row=bad):
                self.assertTrue(self.delta(self.original, [bad, *self.cpp[1:]]))

    def test_duplicate_or_invalid_cpp_rows_raise(self):
        for rows in ([self.cpp[0], self.cpp[0]],
                     [{'hand_index': True, 'base_damage': 15, 'card_damage': 18}],
                     ['not-a-row'],
                     [{'base_damage': 15, 'card_damage': 18}]):
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, f'{self.label} rows'):
                self.delta(self.original, rows)
        with self.assertRaisesRegex(ValueError, f'C\\+\\+ {self.label} rows'):
            self.delta(self.original, None)


class RitualDaggerCardObservationTest(DynamicDamageCardObservationCases, unittest.TestCase):
    label = 'Ritual Dagger'
    ids = ('Ritual Dagger', 'RitualDagger')
    rows_fn = staticmethod(ritual_dagger_card_rows)
    delta_fn = staticmethod(ritual_dagger_card_delta)


class GlassKnifeCardObservationTest(DynamicDamageCardObservationCases, unittest.TestCase):
    label = 'Glass Knife'
    ids = ('Glass Knife',)
    rows_fn = staticmethod(glass_knife_card_rows)
    delta_fn = staticmethod(glass_knife_card_delta)


@unittest.skipUnless(TRACE.is_file(), 'requires local replay archive')
class ShiningLightTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with gzip.open(TRACE, 'rt') as f:
            _, rows = read_recording(f, 471)
        cls.intro, cls.result = [r['original']['game_state'] for r in rows[18:20]]

    def setUp(self):
        self.mask = [0] * 146
        self.mask[81:83] = [1, 1]

    def test_only_intro_exposes_enter_and_leave(self):
        self.assertEqual(shining_light_rows(self.intro), [ENTER, LEAVE])
        self.assertIsNone(shining_light_rows(self.result))
        self.assertIsNone(shining_light_rows(dict(self.intro, screen_state={'event_id': 'Other'})))
        self.assertEqual(shining_light_delta(self.intro, [ENTER, LEAVE], self.mask), [])

    def test_visible_offer_does_not_depend_on_hidden_state_or_deck_identity(self):
        game = dict(self.intro, seed=13, deck=[dict(c, uuid='new') for c in reversed(self.intro['deck'])],
                    future_upgrade_targets=[1, 2])
        self.assertEqual(shining_light_rows(game), [ENTER, LEAVE])

    def test_locked_enter_keeps_its_row_but_leave_is_command_zero(self):
        locked = dict(disabled=True, label='Locked', text='[Locked] Requires: Upgradeable Cards')
        leave = self.result['screen_state']['options'][0]
        game = dict(self.intro, choice_list=['leave'],
                    screen_state=dict(self.intro['screen_state'], options=[locked, leave]))
        rows = [dict(ENTER, enabled=False, action=-1, lose_hp=None, upgrade_random_count=None), LEAVE]
        self.assertEqual(shining_light_rows(game), rows)
        self.mask[81] = 0
        self.assertEqual(shining_light_delta(game, rows, self.mask), [])

    def test_malformed_pages_are_not_treated_as_results(self):
        screen = self.intro['screen_state']
        enter, leave = screen['options']
        no_text = enter.copy()
        del no_text['text']
        for options in ([], [no_text, leave], [dict(enter, text='[Enter] Gain 21 HP.'), leave],
                        [enter, dict(leave, choice_index=0)], [dict(enter, disabled=True), leave], [leave]):
            with self.subTest(options=options), self.assertRaises(ValueError):
                shining_light_rows(dict(self.intro, screen_state=dict(screen, options=options)))
        with self.assertRaises(ValueError):
            shining_light_rows(dict(self.intro, choice_list=['leave', 'enter']))

    def test_differences_include_field_and_both_mask_directions(self):
        self.mask[81], self.mask[83] = 0, 1
        delta = shining_light_delta(self.intro, [dict(ENTER, lose_hp=20), LEAVE], self.mask)
        self.assertIn('lose_hp', str(delta))
        self.assertIn('original-only [81]', str(delta))
        self.assertIn('C++-only [83]', str(delta))

    def test_missing_values_are_not_null_and_truncated_masks_cannot_match(self):
        missing = LEAVE.copy()
        del missing['lose_hp']
        self.assertTrue(shining_light_delta(self.intro, [ENTER, missing], self.mask))
        leaked = dict(ENTER, upgrade_targets=[2, 5])
        self.assertIn('upgrade_targets', str(shining_light_delta(self.intro, [leaked, LEAVE], self.mask)))
        with self.assertRaises(ValueError):
            shining_light_delta(self.intro, [ENTER, LEAVE], self.mask[:83])


@unittest.skipUnless((ROOT / 'build/sts_replay').is_file(), 'requires the built sts_replay executable')
class ShiningLightReplayTest(unittest.TestCase):
    def test_event_request_rejects_wrong_screen_or_mutation_before_stepping(self):
        commands = [dict(op='reset', character='DEFECT', seed='32', asc=20),
                    dict(op='env', a=-1, obs=True, event_choices=True),
                    dict(op='env', a=81, obs=True, event_choices=True),
                    dict(op='env', a=-1, obs=True)]
        result = subprocess.run([ROOT / 'build/sts_replay'], check=True, timeout=5, text=True,
                                input=''.join(json.dumps(c) + '\n' for c in commands), capture_output=True)
        start, wrong, action, final = map(json.loads, result.stdout.splitlines())
        self.assertFalse(wrong['ok'])
        self.assertFalse(action['ok'])
        self.assertEqual(start['state'], final['state'])
        self.assertNotIn('event_choices', final)
        self.assertEqual((len(final['obs']), len(final['mask'])), (1783, 146))

    def test_claw_preview_request_is_read_only_and_opt_in(self):
        commands = [dict(op='reset', character='DEFECT', seed='32', asc=20),
                    dict(op='env', a=-1, obs=True, claw_previews=True),
                    dict(op='env', a=-1, obs=True),
                    dict(op='env', a=81, obs=True, claw_previews=True),
                    dict(op='env', a=-1, claw_previews=True)]
        result = subprocess.run([ROOT / 'build/sts_replay'], timeout=5, text=True,
                                input=''.join(json.dumps(c) + '\n' for c in commands), capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        start, observed, legacy, mutation, no_obs = map(json.loads, result.stdout.splitlines())
        self.assertTrue(observed['ok'], observed)
        self.assertIn('claw_previews', observed)
        self.assertEqual(observed['claw_previews'], [])
        self.assertNotIn('claw_previews', legacy)
        self.assertFalse(mutation['ok'])
        self.assertFalse(no_obs['ok'])
        self.assertEqual(start['state'], observed['state'])
        self.assertEqual(observed['state'], legacy['state'])
        self.assertEqual(observed['obs'], legacy['obs'])
        self.assertEqual(observed['mask'], legacy['mask'])

    @unittest.skipUnless(CLAW_TRACE.is_file(), 'requires local replay archive')
    def test_claw_preview_serializes_archived_gash_hand_row_without_mutation(self):
        if 'TOOLKIT' not in os.environ:
            self.skipTest('set TOOLKIT to the original replay toolkit')
        sys.path.insert(0, str(Path(os.environ['TOOLKIT']).resolve()))
        os.environ['STS_REPLAY_EXE'] = str(ROOT / 'build/sts_replay')
        from tools.oracle_adapter import A20Adapter

        with gzip.open(CLAW_TRACE, 'rt') as trace:
            header, rows = read_recording(trace, 91)
        original_hand = rows[53]['original']['game_state']['combat_state']['hand']
        self.assertEqual([i for i, card in enumerate(original_hand) if card.get('id') == 'Gash'], [2])
        sim = A20Adapter(sections=('run', 'combat'))
        sim.reset(simulator_header(header))
        try:
            for row in rows[:54]:
                sim.step(row['command'])
            before = copy.deepcopy(sim.st)

            def request(payload):
                sim.proc.stdin.write(json.dumps(payload) + '\n')
                sim.proc.stdin.flush()
                response = json.loads(sim.proc.stdout.readline())
                self.assertTrue(response['ok'], response)
                sim.st = response['state']
                return response

            legacy = request(dict(op='env', a=-1, obs=True))
            observed = sim.claw_preview_observation()
            repeated = sim.claw_preview_observation()
            expected = [{'hand_index': 2, 'base_damage': 3, 'card_damage': 3,
                         'damage_by_target': [3, 3, None, None, None]}]
            self.assertNotIn('claw_previews', legacy)
            self.assertIn('claw_previews', observed)
            self.assertEqual(observed['claw_previews'], expected)
            self.assertEqual(repeated['claw_previews'], expected)
            self.assertEqual(observed['state']['battle']['hand'][2]['id'], 'Gash')
            self.assertEqual(before, observed['state'])
            self.assertEqual(legacy['state'], observed['state'])
            self.assertEqual(legacy['obs'], observed['obs'])
            self.assertEqual(legacy['mask'], observed['mask'])
            self.assertEqual(observed['state'], repeated['state'])
            self.assertEqual(observed['obs'], repeated['obs'])
            self.assertEqual(observed['mask'], repeated['mask'])
        finally:
            proc = sim.proc
            sim.close()
            if proc is not None:
                proc.stdout.close()

    @unittest.skipUnless((ROOT / 'tests/fixtures').is_dir(), 'requires local replay archive')
    def test_claw_targets_on_natural_fear_potion_route(self):
        # Defect 10X: take Fear Potion on floor 1, Claw on floor 2; no state injection.
        actions = [81, 81, 5, 0, 80, 5, 5, 5, 80, 5, 81, 84, 84, 82, 15, 15, 0, 80, 0, 10, 83, 81, 81, 81]
        query = dict(op='env', a=-1, obs=True, claw_previews=True)
        commands = [dict(op='reset', character='DEFECT', seed='1257', asc=20),
                    *(dict(op='env', a=a) for a in actions), query, dict(op='env', a=50), query]
        result = subprocess.run([ROOT / 'build/sts_replay'], timeout=5, text=True, check=True,
                                input=''.join(json.dumps(c) + '\n' for c in commands), capture_output=True)
        replies = list(map(json.loads, result.stdout.splitlines()))
        self.assertTrue(all(r['ok'] for r in replies))
        before, after = replies[-3], replies[-1]
        self.assertEqual(before['state']['floor'], 3)
        self.assertEqual(before['state']['battle']['potions'][0], 'FearPotion')
        observed = json.loads((ROOT / 'tests/fixtures/a20-diagnostic/defect-10x-claw-hover.hover.json').read_text())
        self.assertEqual([after['claw_previews'][0]['damage_by_target'][t['target']] for t in observed['targets']],
                         [t['damage'] for t in observed['targets']])
        # Fork only the simulator: verify that both legal IDs actually consume Claw
        # and hit the indicated visible monster, not just that both bits are set.
        for probe in observed['targets']:
            row = probe['target']
            action = 5 * observed['hand_index'] + after['state']['battle']['order'][row]
            fork = commands + [dict(op='env', a=action)]
            run = subprocess.run([ROOT / 'build/sts_replay'], timeout=5, text=True, check=True,
                                 input=''.join(json.dumps(c) + '\n' for c in fork), capture_output=True)
            played = json.loads(run.stdout.splitlines()[-1])
            self.assertTrue(played['ok'], played)
            prior, current = after['state']['battle'], played['state']['battle']
            self.assertEqual([c['id'] for c in current['hand']],
                             [c['id'] for i, c in enumerate(prior['hand']) if i != observed['hand_index']])
            for i, slot in enumerate(prior['order']):
                self.assertEqual(prior['monsters'][slot]['hp'] - current['monsters'][slot]['hp'],
                                 probe['damage'] if i == row else 0)
        for r, targets in ((before, [3, 3]), (after, [4, 3])):
            self.assertEqual(r['state']['battle']['hand'][3]['id'], 'Gash')
            self.assertEqual(r['mask'][15:17], [1, 1])
            self.assertEqual(r['claw_previews'], [dict(hand_index=3, base_damage=3, card_damage=3,
                                                       damage_by_target=targets + [None] * 3)])

    @unittest.skipUnless((ROOT / 'tests/fixtures').is_dir(), 'requires local replay archive')
    def test_original_claw_hover_reads_both_targets_without_changing_settled_combat(self):
        base = ROOT / 'tests/fixtures/a20-diagnostic/defect-10x-claw-hover'
        with gzip.open(base.with_suffix('.jsonl.gz'), 'rt') as f:
            header, rows = read_recording(f, 29)
        self.assertEqual((header['mode'], header['render_probe'], header['seed']),
                         ('diagnostic', 'claw-hover', '10X'))
        self.assertEqual(rows[-1]['command'], 'potion use 0 0')
        with gzip.open(base.with_suffix('.states.json.gz'), 'rt') as f:
            states = json.load(f)
        combat = {k: states[k]['game_state']['combat_state'] for k in ('decision', 'idle', 'before', 'after', 'settled')}
        self.assertEqual(combat['decision'], rows[-1]['original']['game_state']['combat_state'])
        before = combat['before']
        for k in ('idle', 'after', 'settled'):
            self.assertEqual(states[k], states['before'], k)
        self.assertEqual([m['intent'] for m in before['monsters']], ['ATTACK', 'ATTACK'])
        hover = json.loads(base.with_suffix('.hover.json').read_text())
        card = before['hand'][hover['hand_index']]
        self.assertEqual((hover['hand_index'], card['id'], card['uuid'], card['damage']),
                         (3, 'Gash', hover['uuid'], 3))
        self.assertEqual(hover['targets'], [dict(target=0, monster='SpikeSlime_S', damage=4),
                                            dict(target=1, monster='AcidSlime_M', damage=3)])

    def test_genetic_preview_request_is_read_only_and_opt_in(self):
        commands = [dict(op='reset', character='DEFECT', seed='32', asc=20),
                    dict(op='env', a=-1, obs=True, genetic_previews=True),
                    dict(op='env', a=-1, obs=True),
                    dict(op='env', a=81, obs=True, genetic_previews=True),
                    dict(op='env', a=-1, genetic_previews=True)]
        result = subprocess.run([ROOT / 'build/sts_replay'], timeout=5, text=True,
                                input=''.join(json.dumps(c) + '\n' for c in commands), capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        start, observed, legacy, mutation, no_obs = map(json.loads, result.stdout.splitlines())
        self.assertTrue(observed['ok'], observed)
        self.assertIn('genetic_previews', observed)
        self.assertEqual(observed['genetic_previews'], [])
        self.assertNotIn('genetic_previews', legacy)
        self.assertFalse(mutation['ok'])
        self.assertFalse(no_obs['ok'])
        self.assertEqual(start['state'], observed['state'])
        self.assertEqual(observed['state'], legacy['state'])
        self.assertEqual(observed['obs'], legacy['obs'])
        self.assertEqual(observed['mask'], legacy['mask'])

    def test_ritual_dagger_and_glass_knife_preview_requests_are_read_only_and_opt_in(self):
        commands = [dict(op='reset', character='DEFECT', seed='32', asc=20),
                    dict(op='env', a=-1, obs=True, ritual_dagger_previews=True, glass_knife_previews=True),
                    dict(op='env', a=-1, obs=True),
                    dict(op='env', a=81, obs=True, ritual_dagger_previews=True),
                    dict(op='env', a=81, obs=True, glass_knife_previews=True),
                    dict(op='env', a=-1, ritual_dagger_previews=True),
                    dict(op='env', a=-1, glass_knife_previews=True)]
        result = subprocess.run([ROOT / 'build/sts_replay'], timeout=5, text=True,
                                input=''.join(json.dumps(c) + '\n' for c in commands), capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        start, observed, legacy, dagger_mutation, knife_mutation, dagger_no_obs, knife_no_obs = map(
            json.loads, result.stdout.splitlines())
        self.assertTrue(observed['ok'], observed)
        self.assertEqual(observed['ritual_dagger_previews'], [])
        self.assertEqual(observed['glass_knife_previews'], [])
        self.assertNotIn('ritual_dagger_previews', legacy)
        self.assertNotIn('glass_knife_previews', legacy)
        self.assertFalse(dagger_mutation['ok'])
        self.assertFalse(knife_mutation['ok'])
        self.assertFalse(dagger_no_obs['ok'])
        self.assertFalse(knife_no_obs['ok'])
        self.assertEqual(start['state'], observed['state'])
        self.assertEqual(observed['state'], legacy['state'])
        self.assertEqual(observed['obs'], legacy['obs'])
        self.assertEqual(observed['mask'], legacy['mask'])


@unittest.skipUnless((ROOT / 'tests/fixtures').is_dir(), 'requires local replay archive')
@unittest.skipUnless((ROOT / 'build/sts_replay').is_file(), 'requires the built sts_replay executable')
class ArchivedReplayTest(unittest.TestCase):
    def test_genetic_check_matches_archived_schema_three_original_trace(self):
        if 'TOOLKIT' not in os.environ:
            self.skipTest('set TOOLKIT to the original replay toolkit')
        trace = ROOT / 'tests/fixtures/a20-observation/defect-78-genetic-schema3.jsonl.gz'
        run = subprocess.run([sys.executable, '-m', 'tools.oracle_replay', trace,
                              '--expect-steps', '35', '--toolkit', os.environ['TOOLKIT'],
                              '--check-genetic-block'], cwd=ROOT, text=True, capture_output=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        self.assertIn('Genetic Algorithm base/current block matched: 2 rows in 2 frames', run.stdout)

    def test_original_glass_knife_decay_and_claw_growth(self):
        if 'TOOLKIT' not in os.environ:
            self.skipTest('set TOOLKIT to the original replay toolkit')
        for name, steps, flag, label in (
                ('silent-2n-glass-knife', 18, '--check-glass-knife', 'Glass Knife'),
                ('defect-1a-claw-growth', 17, '--check-claw-damage', 'Claw')):
            with self.subTest(trace=name):
                trace = ROOT / f'tests/fixtures/a20-observation/{name}.jsonl.gz'
                run = subprocess.run([sys.executable, '-m', 'tools.oracle_replay', trace,
                                      '--expect-steps', str(steps), '--toolkit', os.environ['TOOLKIT'], flag,
                                      '--require-fixed-frame-sha256',
                                      'e021a52cf88e83739ea76a410f5ac56e0676507167daa3934f39fa9df8a5ac78'],
                                     cwd=ROOT, text=True, capture_output=True, timeout=30)
                self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
                self.assertIn(f'{label} base/current damage matched: 2 rows in 2 frames', run.stdout)

    def test_original_ritual_dagger_kill_and_next_combat_hand(self):
        if 'TOOLKIT' not in os.environ:
            self.skipTest('set TOOLKIT to the original replay toolkit')
        trace = TRACE.with_name('watcher-3-ritual-dagger-growth.jsonl.gz')
        with gzip.open(trace, 'rt') as f:
            header, rows = read_recording(f, 261)
        self.assertEqual((header['mode'], header['frame_timing']), ('diagnostic', 'recorder'))
        self.assertEqual([(r['step'], c['hand_index'], c['base_damage'], c['card_damage']) for r in rows
                          for c in ritual_dagger_card_rows(r['original']) or []],
                         [(232, 4, 15, 115), (233, 4, 15, 115), (260, 4, 18, 88), (261, 4, 18, 88)])
        run = subprocess.run([sys.executable, '-m', 'tools.oracle_replay', trace, '--expect-steps', '261',
                              '--toolkit', os.environ['TOOLKIT'], '--check-ritual-dagger'], cwd=ROOT,
                             text=True, capture_output=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        self.assertIn('Ritual Dagger base/current damage matched: 4 rows in 4 frames', run.stdout)

    def test_original_dynamic_card_changes_are_located_on_the_later_hand_row(self):
        if 'TOOLKIT' not in os.environ:
            self.skipTest('set TOOLKIT to the original replay toolkit')
        for name, flag, step, index, source, field, old in (
                ('defect-78-genetic-schema3', '--check-genetic-block', 35, 0, 'block', 'card_block', 3),
                ('silent-2n-glass-knife', '--check-glass-knife', 18, 1, 'damage', 'card_damage', 4),
                ('defect-1a-claw-growth', '--check-claw-damage', 17, 3, 'base_damage', 'base_damage', 5)):
            with self.subTest(trace=name), tempfile.TemporaryDirectory() as directory:
                with gzip.open(ROOT / f'tests/fixtures/a20-observation/{name}.jsonl.gz', 'rt') as f:
                    header, rows = read_recording(f, step)
                row = rows[-1]
                card = row['original']['game_state']['combat_state']['hand'][index]
                self.assertEqual(card[source], old)
                card[source] += 1
                path = Path(directory) / 'changed.jsonl'
                path.write_text(''.join(json.dumps(r) + '\n' for r in [header, *rows]))
                run = subprocess.run([sys.executable, '-m', 'tools.oracle_replay', path, flag,
                                      '--expect-steps', str(step), '--toolkit', os.environ['TOOLKIT']],
                                     cwd=ROOT, text=True, capture_output=True, timeout=30)
                self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
                self.assertIn(f"at {step} ({row['command']}): hand[{index}].{field}: "
                              f"original {old + 1}; C++ {old}", run.stdout)

    def test_genetic_check_rejects_archived_claw_trace_without_schema_three_rows(self):
        if 'TOOLKIT' not in os.environ:
            self.skipTest('set TOOLKIT to the original replay toolkit')
        trace = ROOT / 'tests/fixtures/a20-observation/defect-42003-claw.jsonl.gz'
        for flags in (['--check-genetic-block'], ['--check-claw-damage', '--check-genetic-block']):
            with self.subTest(flags=flags):
                run = subprocess.run([sys.executable, '-m', 'tools.oracle_replay', trace,
                                      '--expect-steps', '54', '--toolkit', os.environ['TOOLKIT'], *flags],
                                     cwd=ROOT, text=True, capture_output=True, timeout=30)
                self.assertNotEqual(run.returncode, 0)
                self.assertIn('no comparable Genetic Algorithm block values', run.stderr)

    def test_ritual_dagger_and_glass_knife_checks_reject_archived_claw_trace_without_samples(self):
        if 'TOOLKIT' not in os.environ:
            self.skipTest('set TOOLKIT to the original replay toolkit')
        trace = ROOT / 'tests/fixtures/a20-observation/defect-42003-claw.jsonl.gz'
        cases = ((['--check-ritual-dagger'], 'no comparable Ritual Dagger values'),
                 (['--check-glass-knife'], 'no comparable Glass Knife values'),
                 (['--check-claw-damage', '--check-ritual-dagger'], 'no comparable Ritual Dagger values'),
                 (['--check-claw-damage', '--check-glass-knife'], 'no comparable Glass Knife values'))
        for flags, message in cases:
            with self.subTest(flags=flags):
                run = subprocess.run([sys.executable, '-m', 'tools.oracle_replay', trace,
                                      '--expect-steps', '54', '--toolkit', os.environ['TOOLKIT'], *flags],
                                     cwd=ROOT, text=True, capture_output=True, timeout=30)
                self.assertNotEqual(run.returncode, 0)
                self.assertIn(message, run.stderr)

    def test_claw_check_rejects_archived_gash_without_schema_two_values(self):
        if 'TOOLKIT' not in os.environ:
            self.skipTest('set TOOLKIT to the original replay toolkit')
        run = subprocess.run([sys.executable, '-m', 'tools.oracle_replay', CLAW_TRACE,
                              '--expect-steps', '91', '--toolkit', os.environ['TOOLKIT'],
                              '--check-claw-damage'], cwd=ROOT, text=True, capture_output=True, timeout=30)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn('extension 2', run.stderr)

    def test_original_schema_two_prefix_matches_claw_base_and_current_damage(self):
        if 'TOOLKIT' not in os.environ:
            self.skipTest('set TOOLKIT to the original replay toolkit')
        trace = ROOT / 'tests/fixtures/a20-observation/defect-42003-claw.jsonl.gz'
        run = subprocess.run([sys.executable, '-m', 'tools.oracle_replay', trace,
                              '--expect-steps', '54', '--toolkit', os.environ['TOOLKIT'],
                              '--check-claw-damage'], cwd=ROOT, text=True, capture_output=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        self.assertIn('Claw base/current damage matched: 1 rows in 1 frames', run.stdout)

    def replay(self, path, steps, *flags):
        if 'TOOLKIT' not in os.environ:
            self.skipTest('set TOOLKIT to the original replay toolkit')
        return subprocess.run([sys.executable, '-m', 'tools.oracle_replay', path, '--expect-steps', str(steps),
                               '--toolkit', Path(os.environ['TOOLKIT']).resolve(), '--check-shining-light', *flags],
                              cwd=ROOT, text=True, capture_output=True, timeout=30)

    def test_one_intro_on_full_trace_with_rng(self):
        run = self.replay(TRACE, 471, '--check-all-rng')
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        self.assertIn('471 recorded decisions match', run.stdout)
        self.assertIn('Shining Light initial pages matched: 1', run.stdout)

    def test_no_sample_does_not_pass(self):
        run = self.replay(ROOT / 'tests/fixtures/a20-terminal/defect-42003.jsonl.gz', 91)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn('no Shining Light initial pages', run.stderr)

    def test_wrong_original_cost_fails_at_step_19(self):
        with gzip.open(TRACE, 'rt') as f:
            header, rows = read_recording(f, 471)
        option = rows[18]['original']['game_state']['screen_state']['options'][0]
        option['text'] = option['text'].replace('21 HP', '20 HP')
        with tempfile.TemporaryDirectory() as tmp:
            trace = Path(tmp) / 'wrong-cost.jsonl'
            trace.write_text(''.join(json.dumps(r) + '\n' for r in [header, *rows[:19]]))
            run = self.replay(trace, 19)
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn('at 19 (choose 1)', run.stdout)
        self.assertIn('lose_hp: original 20; C++ 21', run.stdout)
