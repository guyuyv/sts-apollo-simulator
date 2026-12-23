import importlib.util
import unittest


@unittest.skipUnless(importlib.util.find_spec('sts_env'), 'requires PYTHONPATH=build')
class PolicyBatchTest(unittest.TestCase):
    def setUp(self):
        import numpy as np
        import sts_env
        self.np = np
        self.batch = sts_env.VecEnv(2, 20, threads=2, max_steps=2, characters=['SILENT', 'DEFECT'])
        self.batch.reset([47, 45])
        self.env = sts_env.Env()
        self.env.reset(47, 20, character='SILENT')

    def test_no_legacy_action_or_duplicate_policy_api(self):
        import sts_env
        for name in ('PolicyEnv', 'PolicyVecEnv', 'HAND_PILOT_COLUMNS', 'PLAY_PILOT_COLUMNS', 'ACT_CHOOSE'):
            self.assertFalse(hasattr(sts_env, name), name)
        with self.assertRaises(TypeError):
            self.env.step(81)
        with self.assertRaises(TypeError):
            self.batch.step(self.np.zeros(2, dtype=self.np.int32))
        with self.assertRaises(TypeError):
            sts_env.VecEnv(1, 20, play_pilot=True)
        self.assertEqual(self.batch.obs.shape, (2, sts_env.OBS_SIZE))
        self.assertEqual(self.batch.obs.dtype, self.np.float32)
        self.assertEqual(self.batch.mask.dtype, self.np.uint8)
        self.assertEqual(self.batch.decision_ids.dtype, self.np.uint64)
        self.assertFalse(self.env.observe()['tables']['run'].flags.writeable)

    def test_unaligned_inputs_reject_the_whole_batch(self):
        b, np = self.batch, self.np
        ids = b.decision_ids
        rows = np.zeros(2, dtype=np.int32)
        for i, src in enumerate((ids, rows)):
            with self.subTest(dtype=src.dtype):
                args = [ids, rows]
                args[i] = np.ndarray(src.shape, src.dtype, bytearray(src.nbytes + 1), offset=1)
                args[i][:] = src
                self.assertFalse(args[i].flags.aligned)
                with self.assertRaises(ValueError):
                    b.step(*args)
                np.testing.assert_array_equal(b.decision_ids, ids)

    def test_equivalent_native_dtypes(self):
        b, np = self.batch, self.np
        ids = b.decision_ids.view(np.dtype(np.uint64, copy=True))
        rows = np.zeros(2, dtype=np.dtype(np.int32, copy=True))
        self.assertFalse(b.step(ids, rows).any())

    def test_stale_slot(self):
        b, np = self.batch, self.np
        before = b.obs.copy()
        ids = b.decision_ids.copy()
        a = np.array([1, 0], dtype=np.int32)
        for bad in (a.astype(float), a.reshape(2, 1), a[::-1]):
            with self.assertRaises((ValueError, TypeError)):
                b.step(ids, bad)
        np.testing.assert_array_equal(b.obs, before)
        ids[0] -= 1
        self.assertEqual(b.step(ids, a).tolist(), [True, False])
        np.testing.assert_array_equal(b.obs[0], before[0])
        self.assertFalse(np.array_equal(b.obs[1], before[1]))
        b.reset([47, 45])
        self.assertTrue(b.step(ids, a).all())

    def test_mixed_final(self):
        b, np = self.batch, self.np
        e = self.env
        self.assertFalse(b.tables['deck'].flags.writeable)
        self.assertTrue(np.shares_memory(b.tables['hand'], b.obs))
        for step in range(2):
            frame = e.observe()
            for name, rows in frame['tables'].items():
                np.testing.assert_array_equal(rows, b.tables[name][0])
            np.testing.assert_array_equal(frame['mask'], b.mask[0])
            self.assertTrue(e.step(frame['decision_id'], 0))
            self.assertFalse(e.step(frame['decision_id'], 0))
            b.step(b.decision_ids, np.array([0, -1], dtype=np.int32))
        self.assertEqual(b.truncated.tolist(), [1, 0])
        self.assertFalse(b.terminated.any())
        self.assertTrue(b.final_mask[0].any())
        self.assertFalse(b.final_obs[1].any())
        for name, rows in e.observe()['tables'].items():
            np.testing.assert_array_equal(rows, b.final_tables[name][0])
        b.reset([47, 45])
        self.assertFalse(b.final_obs.any() or b.final_mask.any())

    def test_terminal_and_live_slots(self):
        import sts_env
        b, np = sts_env.VecEnv(2, 20, threads=2), self.np
        b.reset([19, 23])
        rng = np.random.default_rng(13)
        for _ in range(1000):
            actions = np.array([rng.choice(np.flatnonzero(mask)) for mask in b.mask], dtype=np.int32)
            self.assertFalse(b.step(b.decision_ids, actions).any())
            if b.terminated.sum() == 1:
                ended = b.terminated.astype(bool)
                self.assertFalse(b.final_mask[ended].any())
                self.assertTrue(b.mask[ended].any())
                self.assertFalse(b.final_obs[~ended].any())
                self.assertTrue(b.pop_episodes())
                return
        self.fail('no mixed termination')
