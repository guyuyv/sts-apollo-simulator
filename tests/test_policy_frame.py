import importlib.util
import json
from pathlib import Path
import subprocess
import unittest


@unittest.skipUnless(importlib.util.find_spec('sts_env'), 'requires PYTHONPATH=build')
class PolicyFrameTest(unittest.TestCase):
    def test_current_generation_only(self):
        cmds = [dict(op='reset', seed='47', asc=20, character='SILENT'),
                dict(op='policy_observe'), dict(op='policy_observe'),
                dict(op='policy_step', decision_id=1, action_id=1),
                dict(op='policy_step', decision_id=1, action_id=1), dict(op='policy_observe')]
        out = subprocess.check_output(['build/sts_replay'], input=''.join(json.dumps(c)+'\n' for c in cmds), text=True)
        _, a, b, c, stale, d = map(json.loads, out.splitlines())
        self.assertTrue(a['ok'], a)
        self.assertEqual(a['frame'], b['frame'])
        self.assertEqual(sum(a['frame']['mask']), 4)
        self.assertTrue(c['ok'], c)
        self.assertFalse(stale['ok'])
        self.assertEqual(c['frame'], d['frame'])
        self.assertEqual(d['frame']['decision_id'], 2)

    def test_console_hand_setup_checks_capacity_and_invalidates_prior_actions(self):
        add = dict(op='hand_add', card='Night Terror', upgraded=False)
        cmds = [dict(op='reset', seed='47', asc=20, character='SILENT'), add]
        # Silent 1C, first combat with seven cards. Setup is not a public action.
        cmds.extend(dict(op='policy_step', decision_id=i, action_id=a) for i, a in enumerate((1, 0, 1, 3, 3), 1))
        cmds.extend([dict(add, card='INVALID'), add, dict(op='policy_step', decision_id=6, action_id=0),
                     add, add, add, dict(op='policy_observe')])
        out = subprocess.check_output(['build/sts_replay'], input=''.join(json.dumps(c)+'\n' for c in cmds), text=True)
        results = list(map(json.loads, out.splitlines()))
        self.assertEqual([r.get('error') for r in results if not r['ok']],
                         ['not a combat decision', 'unknown card', 'invalid or stale policy action', 'hand full'])
        frame = results[-1]['frame']
        self.assertEqual(frame['decision_id'], 9)
        self.assertEqual(sum(row[0] for row in frame['tables']['hand']), 10)

    def test_entropic_brew_potency_counts_all_slots(self):
        import sts_env
        e = sts_env.Env()
        e.reset(47, 20, character='SILENT')  # 1C: Neow, Ghost in a Jar, Entropic Brew
        for action in (1, 0, 1):
            self.assertTrue(e.step(e.observe()['decision_id'], action))
        potions = e.observe()['tables']['potions']
        self.assertEqual(potions[:2, -2:].tolist(), [[1, 1], [1, 2]])

    @unittest.skipUnless(Path('tests/fixtures').is_dir(), 'requires local replay archive')
    def test_direct_offer_and_first_turn(self):
        import gzip
        import sts_env
        from tools.original_policy import OriginalPolicy
        from tools.policy_matrix import compare_frames
        schema = sts_env.policy_schema()
        policy = OriginalPolicy(schema)
        e = sts_env.Env()
        e.reset(45, 20, character='DEFECT')
        with gzip.open('tests/fixtures/a20-observation/defect-1a-claw-growth.jsonl.gz') as trace:
            next(trace)
            for r in map(json.loads, trace):
                policy.advance(r['command'], r['original'])
                original = policy.observe(r['original'])
                if r['step'] not in (2, 3, 5, 6):
                    continue
                frame = e.observe()
                frame['tables'] = {k: v.tolist() for k, v in frame['tables'].items()}
                frame['mask'] = frame['mask'].tolist()
                self.assertIsNone(compare_frames(original, frame, schema)['difference'], r['step'])
                if r['step'] == 6:
                    return
                self.assertTrue(e.step(frame['decision_id'], 0))
        self.fail('missing first combat')

    def test_schema_roundtrip(self):
        import sts_env
        schema = sts_env.policy_schema()
        result = subprocess.check_output(['build/sts_replay'], input=b'{"op":"policy_schema"}\n')
        self.assertEqual(json.loads(result)['schema'], schema)
        self.assertEqual(schema['version'], 10)
        self.assertEqual(sts_env.OBS_VERSION, schema['version'])
        self.assertEqual(sts_env.OBS_SIZE, schema['size'])
        self.assertEqual(sts_env.OBS_LAYOUT, {t['name']: (t['offset'], t['rows'], len(t['columns']))
                                              for t in schema['tables']})
        self.assertEqual(list(sts_env.CHOICE_KINDS), schema['enums']['choice'])
        self.assertEqual(list(sts_env.SCREEN_NAMES), schema['enums']['page'])
        self.assertEqual(schema['enums']['orb'], ['EMPTY', 'DARK', 'FROST', 'PLASMA', 'LIGHTNING'])
        self.assertEqual(list(sts_env.ORB_NAMES), schema['enums']['orb'])
        self.assertEqual(list(sts_env.CHARACTERS), schema['enums']['character'])
        self.assertEqual(list(sts_env.STANCE_NAMES), schema['enums']['stance'])
        self.assertEqual(sts_env.N_ACTIONS, schema['tables'][-1]['rows'])
        names = 'run player deck hand draw discard exhaust monsters powers orbs relics potions map choices actions'
        self.assertEqual([t['name'] for t in schema['tables']], names.split())
        end = 0
        for i, t in enumerate(schema['tables'], 1):
            self.assertEqual((t['id'], t['offset']), (i, end))
            columns = t['columns']
            self.assertEqual(len({c['name'] for c in columns}), len(columns))
            for c in columns:
                self.assertTrue(all(c[k] for k in ('type', 'unit', 'applicability')))
            end += len(columns) * t['rows']
        self.assertEqual(end, schema['size'])
        self.assertEqual(schema['tables'][-1]['rows'], 146)
        for i in range(3, 7):
            self.assertEqual(schema['tables'][i]['columns'], schema['tables'][2]['columns'])
