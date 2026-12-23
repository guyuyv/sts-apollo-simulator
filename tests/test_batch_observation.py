"""Exercise the public v10 buffers against original decisions, without training dependencies."""
import gzip
import importlib.util
import json
from pathlib import Path
import unittest

from tools.original_policy import OriginalPolicy


FIXTURES = Path(__file__).parent / 'fixtures'


def reply(name, step):
    with gzip.open(FIXTURES / (name + '.jsonl.gz')) as f:
        next(f)
        return next(row['original'] for row in map(json.loads, f) if row['step'] == step)


@unittest.skipUnless(importlib.util.find_spec('sts_env'), 'requires PYTHONPATH=build')
class BatchObservationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import numpy as np
        import sts_env
        cls.np, cls.native = np, sts_env
        cls.schema = sts_env.policy_schema()
        cls.cols = {t['name']: [c['name'] for c in t['columns']] for t in cls.schema['tables']}

    def run_to_cut(self, seed, char, actions):
        b = self.native.VecEnv(1, 20, characters=char, max_steps=len(actions))
        b.reset([seed])
        for a in actions:
            self.assertFalse(b.step(b.decision_ids, self.np.array([a], dtype=self.np.int32)).any())
        self.assertTrue(b.truncated[0])
        return b

    def test_hand_before_auto_reset_has_distinct_duplicate_cards(self):
        actions = (1, 0, 1, 3, 3)
        batch = self.run_to_cut(47, 'SILENT', actions)
        env = self.native.Env()
        env.reset(47, 20, character='SILENT')
        for a in actions:
            self.assertTrue(env.step(env.observe()['decision_id'], a))
        hand = batch.final_tables['hand'][0]
        self.np.testing.assert_array_equal(hand, env.observe()['tables']['hand'])
        self.assertFalse(batch.tables['hand'].any())
        self.assertEqual(hand[:, self.cols['hand'].index('present')].sum(), 7)
        self.assertEqual(hand[0, 1], hand[3, 1])
        batch.reset([47])
        self.assertFalse(hand.any())

    @unittest.skipUnless(FIXTURES.is_dir(), 'requires local replay archive')
    def test_archived_hand_rows_match_batch_projection(self):
        for name, seed, char, actions, step in [
                ('defect-1a-claw-growth', 45, 'DEFECT', [0, 0, 0], 6),
                ('silent-2n-glass-knife', 93, 'SILENT', [2, 0, 0], 6),
                ('defect-78-genetic-schema3', 253, 'DEFECT', [0, 2, 0, 4], 7)]:
            with self.subTest(name=name):
                original = reply('a20-observation/' + name, step)
                policy = OriginalPolicy(self.schema)
                frame = policy.observe(original)
                expected = frame['tables']['hand']
                batch = self.run_to_cut(seed, char, actions)
                # These recordings predate the per-card retain flag.
                for i, key in enumerate(self.cols['hand']):
                    if key != 'retain':
                        self.np.testing.assert_array_equal(batch.final_tables['hand'][0, :, i],
                                                           [r[i] for r in expected], key)
                game = original['game_state']
                hand = game['combat_state']['hand']
                game['seed'] = 999
                game['combat_state']['draw_pile'].reverse()
                for card in hand:
                    card['uuid'] = 'hidden'
                self.assertEqual(policy.observe(original)['tables']['hand'], expected)
                hand[0]['cost'] += 1
                self.assertNotEqual(policy.observe(original)['tables']['hand'], expected)
                del hand[0]['cost']
                self.assertIn('hand.0.cost', policy.observe(original)['missing'])
                game['combat_state']['hand'] = hand * 3
                with self.assertRaisesRegex(ValueError, 'hand needs .* limit 10'):
                    policy.observe(original)

    @unittest.skipUnless(FIXTURES.is_dir(), 'requires local replay archive')
    def test_claw_targets_after_fear_potion(self):
        route = [0, 0, 1, 0, 0, 1, 1, 1, 0, 1, 0, 0, 2, 1, 2, 2, 0, 3, 0, 2, 2, 2, 1, 1, 1, 5]
        batch = self.run_to_cut(1257, 'DEFECT', route)
        original = reply('a20-diagnostic/defect-10x-claw-hover', 29)
        expected = OriginalPolicy(self.schema).observe(original)
        rows = batch.final_tables['actions'][0]
        self.np.testing.assert_array_equal(rows, expected['tables']['actions'])
        self.np.testing.assert_array_equal(rows[:, 0], batch.final_mask[0])
        self.assertEqual(rows[2:4].tolist(), [[1, 0, 4, 3, 8, 0], [1, 0, 4, 3, 8, 1]])
        # The hover-only 4/3 preview is tested in test_event_observation, not a policy feature.
        self.assertNotIn('damage', self.cols['actions'])
        self.assertEqual(batch.final_tables['hand'][0, 3, self.cols['hand'].index('damage')], 3)
        original['game_state']['combat_state']['monsters'][0].pop('is_gone')
        with self.assertRaisesRegex(KeyError, 'is_gone'):
            OriginalPolicy(self.schema).observe(original)

    @unittest.skipUnless(FIXTURES.is_dir(), 'requires local replay archive')
    def test_original_event_choices_map_to_shared_choice_rows(self):
        original = reply('a20-fixed-frame/silent-1c-survivor-reselect', 2)
        expected = OriginalPolicy(self.schema).observe(original)
        batch = self.native.VecEnv(1, 20, characters='SILENT')
        batch.reset([47])
        rows = batch.tables['actions'][0]
        self.np.testing.assert_array_equal(rows, expected['tables']['actions'])
        self.assertEqual(rows[:4].tolist(), [[1, 4, 14, i, 0, -1] for i in range(4)])
        self.assertEqual(self.np.flatnonzero(batch.mask[0]).tolist(), [0, 1, 2, 3])

    def test_hand_keeps_known_zero_cost(self):
        batch = self.run_to_cut(45, 'DEFECT', [0, 0, 0])
        claw = dict(zip(self.cols['hand'], batch.final_tables['hand'][0, 1]))
        self.assertEqual(self.native.CARD_IDS[int(claw['card_id'])], 'Gash')
        self.assertEqual([claw[k] for k in ('present', 'cost_known', 'cost', 'damage_known',
                                            'base_damage', 'damage', 'block_known')], [1, 1, 0, 1, 3, 3, 0])

    def test_final_rows_survive_auto_reset_but_not_explicit_reset(self):
        np = self.np
        chars, seeds = ['SILENT', 'DEFECT'], [47, 253]
        batch = self.native.VecEnv(2, 20, threads=2, max_steps=1, characters=chars)
        batch.reset(seeds)
        for episode in range(2):
            actions = batch.mask.argmax(axis=1).astype(np.int32)
            self.assertFalse(batch.step(batch.decision_ids, actions).any())
            np.testing.assert_array_equal(batch.truncated, [1, 1])
            for i, char in enumerate(chars):
                env = self.native.Env()
                seed = seeds[i] + 2 * episode
                env.reset(seed, 20, character=char)
                self.assertTrue(env.step(env.observe()['decision_id'], int(actions[i])))
                for name, data in env.observe()['tables'].items():
                    np.testing.assert_array_equal(batch.final_tables[name][i], data)
                env.reset(seed + 2, 20, character=char)
                for name, data in env.observe()['tables'].items():
                    np.testing.assert_array_equal(batch.tables[name][i], data)
            self.assertFalse(np.shares_memory(batch.obs, batch.final_obs))
        batch.reset(seeds)
        self.assertFalse(batch.truncated.any() or batch.final_obs.any())
