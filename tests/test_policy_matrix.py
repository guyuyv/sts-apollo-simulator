import copy
import gzip
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import policy_matrix as matrix


class MatrixTest(unittest.TestCase):
    def test_boss_chest_requires_explicit_proceed(self):
        reply = {'available_commands': ['proceed'], 'game_state': {'screen_type': 'CHEST',
                 'screen_state': {'chest_open': True, 'chest_type': 'BossChest'}}}
        self.assertFalse(matrix._transition(reply))

    def test_missing_is_not_equal(self):
        schema = {'tables': [{'name': 'player', 'rows': 1, 'columns': [{'name': 'hp'}]}]}
        frame = dict(tables={'player': [[0]]}, missing=['player.0.hp'], mask=[])
        result = matrix.compare_frames(frame, frame, schema)
        self.assertEqual(result['matched_fields'], 0)
        self.assertFalse(result['difference'])

    def test_stop_one_trace_only(self):
        with patch.object(matrix, 'compare_trace', side_effect=[ValueError('bad row'), {'file': 'b', 'status': 'aligned'}]) as compare:
            results = matrix.scan(['a', 'b'], {}, None, None)
        self.assertEqual(compare.call_count, 2)
        self.assertEqual([r['status'] for r in results['traces']], ['error', 'aligned'])
        self.assertFalse(results['ok'])
        self.assertFalse(matrix.scan([], {}, None, None)['ok'])

    def test_legacy_alignment_uses_private_picks_not_public_actions(self):
        from types import SimpleNamespace
        sim = SimpleNamespace(hand_sel=[3, 1], pile_sel=[], grid_sel=[], seek_sel=[], match_first=0,
                              card_screen=0, shop_open=False)
        self.assertEqual(matrix.legacy_context(sim), dict(multi_sel=[3, 1], match_first=0, reward_index=0,
                                                         shop_open=False))

    def test_gate_requires_all_negative_controls(self):
        def trace(path, *args, **kwargs):
            status = 'expected_difference' if path in matrix.NEGATIVES else 'aligned'
            return dict(file=path, status=status, legacy=dict(status=status), pages={'TERMINAL': 1})
        controls = list(matrix.NEGATIVES)
        with patch.object(matrix, 'compare_trace', side_effect=trace), patch.object(matrix, 'REQUIRED', {}), \
                patch.object(matrix, 'HISTORICAL_PAIRS', {}):
            self.assertTrue(matrix.scan(controls, {}, None, None)['ok'])
            report = matrix.scan(controls[1:] + ['other'], {}, None, None)
            self.assertFalse(report['ok'])
            self.assertEqual(report['missing_negatives'], controls[:1])

    @unittest.skipUnless(os.environ.get('TOOLKIT'), 'requires replay toolkit')
    @unittest.skipUnless(Path('tests/fixtures').is_dir(), 'requires local replay archive')
    def test_gate_accepts_only_the_exact_verified_pair(self):
        import sts_env
        name = 'a20-fixed-frame/ironclad-22222-neow-transform-cancel.jsonl.gz'
        old = Path('tests/fixtures') / name
        new = old.with_name(old.name.replace('.jsonl.gz', '-ready.jsonl.gz'))
        schema = sts_env.policy_schema()
        def replay(path):
            return matrix.compare_trace(path, schema, 'build/sts_replay', os.environ['TOOLKIT'])
        original, stable = replay(old), replay(new)
        original['pages']['TERMINAL'] = 1  # isolate the pair gate from unrelated coverage checks
        def scan(*results):
            with patch.object(matrix, 'compare_trace', side_effect=copy.deepcopy(results)):
                return matrix.scan([x['file'] for x in results], {}, None, None)
        with patch.object(matrix, 'HISTORICAL_PAIRS', {name: matrix.HISTORICAL_PAIRS[name]}), \
                patch.object(matrix, 'NEGATIVES', {}), patch.object(matrix, 'REQUIRED', {}):
            for pair in ((original, stable), (stable, original)):
                report = scan(*pair)
                self.assertTrue(report['ok'])
                entry = next(t for t in report['traces'] if t['file'] == str(old))
                self.assertEqual(entry['status'], 'unready')
                self.assertEqual(entry['replaced_by'], str(new))
                self.assertEqual(entry['compared_actions'], original['compared_actions'])
            self.assertFalse(scan(original)['ok'])
            self.assertFalse(scan(dict(original, native_error='policy_observe failed'), stable)['ok'])
            self.assertFalse(scan(stable, dict(original, file='different.jsonl.gz'))['ok'])
            self.assertFalse(scan(original, stable, dict(original, file='new-unready.jsonl.gz'))['ok'])
            for bad in (dict(status='difference'), dict(status='unready'), dict(legacy={'status': 'difference'}),
                        dict(missing={'run.task': 1})):
                self.assertFalse(scan(original, dict(stable, **bad))['ok'])
            with tempfile.TemporaryDirectory() as root:
                path = Path(root) / new.parent.name / new.name
                path.parent.mkdir()
                with gzip.open(new) as f:
                    rows = list(map(json.loads, f))
                rows[5]['original']['game_state']['gold'] += 1
                with gzip.open(path, 'wt') as f:
                    f.writelines(json.dumps(r) + '\n' for r in rows)
                changed = dict(stable, sha256=replay(path)['sha256'])
                self.assertFalse(scan(original, changed)['ok'])

    def test_distinct_page_decisions_are_required(self):
        missing = matrix.scan([], {}, None, None)['uncovered_actions']
        for branch in ('CHEST.proceed', 'REST.proceed', 'COMPLETE.proceed', 'CARD_REWARD.select.SINGING_BOWL'):
            self.assertIn(branch, missing)

    def test_negative_must_match_exactly(self):
        path = 'a20-random/THE_SILENT-LYZK027GE.jsonl.gz'
        delta = ['/deck[len]', 15, 16]
        self.assertEqual(matrix.legacy_status(path, 97, delta), 'expected_difference')
        self.assertEqual(matrix.legacy_status(path, 96, delta), 'difference')
        self.assertEqual(matrix.legacy_status(path, 97, [delta[0], 15, 17]), 'difference')
        self.assertEqual(matrix.legacy_status(path, 97, None), 'unexpected_pass')


@unittest.skipUnless(importlib.util.find_spec('sts_env'), 'requires PYTHONPATH=build')
@unittest.skipUnless(Path('tests/fixtures').is_dir(), 'requires local replay archive')
class FrameTest(unittest.TestCase):
    def setUp(self):
        import sts_env
        from tools.original_policy import OriginalPolicy
        self.schema = sts_env.policy_schema()
        self.policy = OriginalPolicy(self.schema)
        with gzip.open('tests/fixtures/a20-diagnostic/defect-10x-claw-hover.jsonl.gz') as f:
            next(f)
            self.rows = [json.loads(line) for line in f]
        self.frame = self.policy.observe(self.rows[3]['original'])

    @unittest.skipUnless(os.environ.get('TOOLKIT'), 'requires replay toolkit')
    def test_nightmare_copies_only_the_confirmed_card_next_turn(self):
        for branch, target, upgrades in [('upgraded', 'Adrenaline', 1), ('reselect', 'Neutralize', 0)]:
            with self.subTest(branch=branch):
                path = Path(f'tests/fixtures/a20-diagnostic/silent-1c-nightmare-{branch}.jsonl.gz')
                with gzip.open(path) as f:
                    header, *rows = map(json.loads, f)
                self.assertEqual(header['mode'], 'diagnostic')
                pending, confirmed, following = [r['original']['game_state']['combat_state'] for r in rows[-3:]]
                self.assertFalse(pending['player']['powers'])
                power, = confirmed['player']['powers']
                self.assertEqual((power['id'], power['amount'], power['card']['id'], power['card']['upgrades']),
                                 ('Night Terror', 3, target, upgrades))
                self.assertFalse(following['player']['powers'])
                self.assertEqual([(c['id'], c['upgrades']) for c in following['hand'] if c['id'] == target],
                                 [(target, upgrades)] * 3)
                result = matrix.compare_trace(path, self.schema, 'build/sts_replay', os.environ['TOOLKIT'])
                self.assertEqual(result['legacy']['status'], 'aligned', result['legacy'])
                self.assertEqual(result['status'], 'aligned', result['difference'])
                self.assertEqual(result['fields']['powers.card_id'], 1)
                self.assertEqual(result['fields']['powers.upgrades'], 1)
                self.assertEqual(result['actions']['HAND_SELECT.deselect.CARD'], int(branch == 'reselect'))
                self.assertEqual(result['actions']['HAND_SELECT.confirm'], 1)
                self.assertEqual(result['actions']['COMBAT.play'], 1)
                self.assertEqual(result['actions']['COMBAT.end'], 1)

    @unittest.skipUnless(os.environ.get('TOOLKIT'), 'requires replay toolkit')
    def test_click_replays_selected_copy_before_reselecting_its_twin(self):
        path = Path('tests/fixtures/a20-fixed-frame/silent-1c-survivor-reselect.jsonl.gz')
        result = matrix.compare_trace(path, self.schema, 'build/sts_replay', os.environ['TOOLKIT'])
        self.assertEqual(result['legacy']['status'], 'aligned', result['legacy'])
        self.assertEqual(result['status'], 'aligned', result['difference'])
        self.assertFalse(result['missing'])
        self.assertEqual(result['actions']['HAND_SELECT.deselect.CARD'], 1)
        self.assertEqual(result['actions']['HAND_SELECT.select.CARD'], 2)
        self.assertEqual(result['actions']['HAND_SELECT.confirm'], 1)
        self.assertEqual(result['actions']['COMBAT.discard'], 1)
        with gzip.open(path) as f:
            rows = list(map(json.loads, f))
        first, second = [rows[i]['original']['game_state']['screen_state']['selected'][0] for i in (9, 11)]
        self.assertEqual(first['id'], second['id'])
        self.assertNotEqual(first['uuid'], second['uuid'])
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'off-target.jsonl.gz'
            self.assertEqual(rows[10]['command'], 'click left 960 380')
            rows[10]['command'] = 'click left 961 380'
            with gzip.open(path, 'wt') as f:
                f.writelines(json.dumps(r) + '\n' for r in rows)
            rejected = matrix.compare_trace(path, self.schema, 'build/sts_replay', os.environ['TOOLKIT'])
            self.assertEqual(rejected['legacy']['step'], 10)
            self.assertEqual(rejected['legacy']['status'], 'difference')
            self.assertNotIn('HAND_SELECT.deselect.CARD', rejected['actions'])

    def test_card_preview_cache_does_not_leak_across_zones(self):
        reply = self.rows[5]['original']
        card = reply['game_state']['combat_state']['discard_pile'][0]
        self.assertEqual(card['base_damage'], 26)
        frame = self.policy.observe(reply)
        card['damage'] = 999
        self.assertEqual(self.policy.observe(reply)['tables']['discard'], frame['tables']['discard'])
        row = dict(zip(self.policy.columns['discard'], frame['tables']['discard'][0]))
        self.assertEqual((row['base_damage'], row['damage']), (26, 26))

    def test_terminal_has_no_upcoming_intent(self):
        with gzip.open('tests/fixtures/a20-terminal/defect-42003.jsonl.gz') as f:
            row = json.loads(list(f)[91])
        frame = self.policy.observe(row['original'])
        self.assertEqual(self.policy.page, 'TERMINAL')
        self.assertEqual(frame['tables']['monsters'][0][8], self.policy._enum('intent', 'NONE'))

    def test_bonfire_grid_uses_public_event_name(self):
        with gzip.open('tests/fixtures/a20-diagnostic/watcher-3-bonfire-cancel.jsonl.gz') as trace:
            next(trace)
            for row in map(json.loads, trace):
                if row['step'] not in (64, 65):
                    continue
                self.policy.advance(row['command'], row['original'])
                frame = self.policy.observe(row['original'])
                if row['step'] == 65:
                    self.assertEqual(frame['tables']['run'][0][self.policy.columns['run'].index('task')], 8)
                    return
        self.fail('missing Bonfire Spirits grid')

    def test_queued_potion_has_its_own_discovery_task(self):
        with gzip.open('tests/fixtures/a20-diagnostic/silent-17-bark-colorlesspotion.jsonl.gz') as trace:
            next(trace)
            for row in map(json.loads, trace):
                self.policy.advance(row['command'], row['original'])
                if not matrix._transition(row['original']):
                    frame = self.policy.observe(row['original'])
                if row['step'] == 14:
                    self.assertEqual(frame['tables']['run'][0][self.policy.columns['run'].index('task')], 3)
                    return
        self.fail('missing queued potion offer')

    def test_last_frame_has_no_successor(self):
        result = matrix.compare_rows(self.rows[3:4], self.schema, lambda row: self.frame)
        self.assertEqual(result['compared_actions'], 0)
        self.assertGreater(result['matched_fields'], 0)

    @unittest.skipUnless(os.environ.get('TOOLKIT'), 'requires replay toolkit')
    def test_same_screen_reruns_recover_the_original_decisions(self):
        def cards(game, zone):
            source = game if zone == 'deck' else game.get('combat_state', {})
            return [(card['id'], card['upgrades']) for card in source.get(zone, [])]

        cases = {'a20-diagnostic/defect-32-smith-cancel': [87],
                 'a20-diagnostic/defect-32-smith-exit': [87, 88],
                 'a20-diagnostic/watcher-3-bonfire-cancel': [67],
                 'a20-diagnostic/silent-8b-open-offer-potion': [10],
                 'a20-fixed-frame/ironclad-22222-neow-transform-cancel': [5],
                 'a20-fixed-frame/silent-6twh0ifx2-purge-cancel': [37, 41],
                 'a20-fixed-frame/silent-gp023644l-neow-upgrade-cancel': [5],
                 'a20-fixed-frame/silent-lyzk027ge-transform-cancel': [97]}
        for route, steps in cases.items():
            with self.subTest(route=route):
                path = Path(f'tests/fixtures/{route}-ready.jsonl.gz')
                with gzip.open(f'tests/fixtures/{route}.jsonl.gz') as f:
                    old, *before = map(json.loads, f)
                with gzip.open(path) as f:
                    new, *after = map(json.loads, f)
                for key in ('character', 'seed', 'ascension', 'profile', 'frame_timing', 'mode'):
                    self.assertEqual(new.get(key), old.get(key), key)
                self.assertEqual(new['communication_mod_version'], '1.2.1-apollo.5')
                self.assertEqual([r['command'] for r in before], [r['command'] for r in after])
                self.assertEqual([r['step'] for r in before if r['original']['ready_for_command'] is False], steps)
                for previous, current in zip(before, after):
                    a, b = previous['original'], current['original']
                    self.assertIs(b['ready_for_command'], True)
                    self.assertCountEqual(a['available_commands'], b['available_commands'])
                    for key in ('screen_type', 'act', 'floor', 'choice_list', 'current_hp', 'max_hp', 'gold'):
                        self.assertEqual(a['game_state'].get(key), b['game_state'].get(key), (current['step'], key))
                    for zone in ('deck', 'hand'):
                        self.assertEqual(cards(a['game_state'], zone), cards(b['game_state'], zone), (current['step'], zone))
                result = matrix.compare_trace(path, self.schema, 'build/sts_replay', os.environ['TOOLKIT'])
                self.assertEqual(result['legacy']['status'], 'aligned', result['legacy'])
                self.assertEqual(result['status'], 'aligned', result['difference'])
                self.assertFalse(result['missing'])

    @unittest.skipUnless(os.environ.get('TOOLKIT'), 'requires replay toolkit')
    def test_scry_refresh_restores_intents_without_repeating_actions(self):
        route = 'tests/fixtures/a20-fixed-frame/watcher-mbgc2cyxs-scry-reselect'
        paths = [Path(route + suffix + '.jsonl.gz') for suffix in ('', '-settled')]
        report = matrix.scan(paths, self.schema, 'build/sts_replay', os.environ['TOOLKIT'])
        first, rerun = report['traces']
        for result in (first, rerun):
            self.assertEqual(result['status'], 'aligned', result['difference'])
            self.assertEqual(result['legacy']['status'], 'aligned')
        self.assertEqual(report['missing_by_extension']['4'],
                         {'monsters.intent': 3, 'monsters.damage': 3, 'monsters.hits': 3})
        self.assertFalse(report['missing_by_extension']['5'])
        self.assertEqual(rerun['matched_fields'], 9)
        self.assertEqual(rerun['compared_actions'], 0)
        self.assertEqual(rerun['duplicate_actions'], first['compared_actions'])
        self.assertEqual(report['actions']['GRID.deselect.CARD'], 1)

    def test_unready_successor_is_not_evidence(self):
        rows = self.rows[3:5]
        rows[1]['original']['ready_for_command'] = False
        result = matrix.compare_rows(rows, self.schema, lambda row: self.frame)
        self.assertEqual(result['status'], 'unready')
        self.assertEqual(result['difference']['step'], 5)
        self.assertEqual(result['compared_actions'], 0)
        self.assertEqual(result['pages'], {'MAP': 1})

    def test_public_negative_requires_same_cell_and_values(self):
        path = 'a20-random/IRONCLAD-YYCUREQGD.jsonl.gz'
        delta = dict(step=85, table='hand', row=0, column='card_id', original=234, native=321)
        self.assertEqual(matrix.public_status(path, delta, self.schema), 'expected_difference')
        for change in [dict(row=1), dict(step=84), dict(native=234), dict(route='legacy')]:
            self.assertEqual(matrix.public_status(path, dict(delta, **change), self.schema), 'difference')
        self.assertEqual(matrix.public_status(path, None, self.schema), 'unexpected_pass')

    def test_successor_required_for_action_credit(self):
        self.policy.advance(self.rows[4]['command'], self.rows[4]['original'])
        bad = self.policy.observe(self.rows[4]['original'])
        bad['tables']['player'][0][1] -= 1
        frames = iter([self.frame, bad])
        result = matrix.compare_rows(self.rows[3:5], self.schema, lambda row: next(frames))
        self.assertEqual(result['compared_actions'], 0)
        self.assertEqual(result['difference']['column'], 'hp')
        self.assertEqual(result['difference']['step'], 5)

    def test_public_step_uses_frame_generation_and_row(self):
        self.policy.advance(self.rows[4]['command'], self.rows[4]['original'])
        from unittest.mock import Mock
        native = Mock(side_effect=[dict(self.frame, decision_id=700), self.policy.observe(self.rows[4]['original'])])
        result = matrix.compare_rows(self.rows[3:5], self.schema, native)
        native.step.assert_called_once_with(700, 0)
        self.assertEqual(result['actions'], {'MAP.select.MAP_NODE': 1})

    def test_extra_action_and_mask_detected(self):
        for key in ('mask', 'actions'):
            native = copy.deepcopy(self.frame)
            if key == 'mask':
                native['mask'][10] = 1
            else:
                native['tables']['actions'][0][3] = 3
            diff = matrix.compare_frames(self.frame, native, self.schema)['difference']
            self.assertEqual(diff['table'], key)

    def test_noncombat_zero_is_not_orb_evidence(self):
        fields = matrix.compare_frames(self.frame, self.frame, self.schema)['fields']
        self.assertEqual(fields['player.hp'], 1)
        self.assertEqual(fields['player.stance'], 0)
        self.assertEqual(fields['player.lightning'], 0)
        self.assertEqual(fields['player.frost'], 0)
        reply = self.rows[4]['original']
        reply['game_state']['combat_state']['player'].update(lightning=0, frost=0)
        combat = self.policy.observe(reply)
        fields = matrix.compare_frames(combat, combat, self.schema)['fields']
        self.assertEqual(fields['player.lightning'], 1)
        self.assertEqual(fields['player.frost'], 1)

    def test_repeated_prefix_can_fill_missing_cells_in_either_order(self):
        rows = self.rows[3:4]
        old = copy.deepcopy(rows)
        del old[0]['original']['game_state']['keys']
        old[0]['original']['game_state'].pop('observation_extension', None)
        def trace(sample, *args, seen):
            return matrix.compare_rows(sample, self.schema, lambda row: self.frame, seen=seen)
        with patch.object(matrix, 'compare_trace', side_effect=trace):
            for samples in ([old, rows, rows], [rows, old, rows]):
                report = matrix.scan(samples, self.schema, None, None)
                self.assertEqual(report['duplicate_frames'], 2)
                self.assertEqual(report['pages'], {'MAP': 1})
                self.assertEqual(report['fields']['run.blue_key'], 1)
                version = str(rows[0]['original']['game_state']['observation_extension'])
                self.assertEqual(report['frames_by_extension'], {'0': 1, version: 2})
                self.assertEqual(report['missing_by_extension']['0']['run.blue_key'], 1)
                self.assertNotIn('run.blue_key', report['missing_by_extension'][version])
                self.assertEqual(report['missing']['run.blue_key'], 1)
                self.assertEqual(report['fields']['player.hp'], 1)
                self.assertEqual(sum(t['matched_fields'] for t in report['traces']), sum(report['fields'].values()))

    def test_scrap_ooze_cost_counts_without_an_upgrade(self):
        with gzip.open('tests/fixtures/a20-fixed-frame/ironclad-42101-prefix.jsonl.gz') as f:
            frame = self.policy.observe(json.loads(list(f)[53])['original'])
        fields = matrix.compare_frames(frame, frame, self.schema)['fields']
        self.assertEqual(fields['choices.lose_hp'], 1)
        self.assertEqual(fields['choices.upgrade_count'], 0)

    def test_event_cost_only_counts_visible_enter_option(self):
        with gzip.open('tests/fixtures/a20-diagnostic/defect-32-focus.jsonl.gz') as f:
            enter, leave = map(json.loads, list(f)[19:21])
        for row, expected in ((enter, 1), (leave, 0)):
            frame = self.policy.observe(row['original'])
            fields = matrix.compare_frames(frame, frame, self.schema)['fields']
            self.assertEqual(fields['choices.lose_hp'], expected)
            self.assertEqual(fields['choices.upgrade_count'], expected)

    def test_ignored_potion_target_does_not_split_the_prefix(self):
        with gzip.open('tests/fixtures/a20-diagnostic/silent-gp023644l-spire-smoke.jsonl.gz') as f:
            rows = list(map(json.loads, list(f)[671:674]))
        frames = []
        for row in rows:
            self.policy.advance(row['command'], row['original'])
            frames.append(self.policy.observe(row['original']))
        seen = {}
        for command in ('potion use 0', 'potion use 0 0'):
            rows[1]['command'] = command
            stream = iter(frames)
            result = matrix.compare_rows(rows, self.schema, lambda row: next(stream), seen=seen)
            self.assertEqual(result['status'], 'aligned', result['difference'])
        self.assertEqual(result['duplicate_actions'], 2)
        self.assertEqual(result['duplicate_frames'], 3)

    def test_shared_prefix_not_two_examples(self):
        self.policy.advance(self.rows[4]['command'], self.rows[4]['original'])
        frames = [self.frame, self.policy.observe(self.rows[4]['original'])]
        def trace(*args, seen):
            stream = iter(frames)
            return matrix.compare_rows(self.rows[3:5], self.schema, lambda row: next(stream), seen=seen)
        with patch.object(matrix, 'compare_trace', side_effect=trace):
            report = matrix.scan(['a', 'b'], self.schema, None, None)
        self.assertEqual(sum(report['actions'].values()), 1)
        self.assertEqual(report['duplicate_actions'], 1)
        self.assertFalse(report['ok'])
